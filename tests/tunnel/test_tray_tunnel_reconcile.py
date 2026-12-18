"""The tray's tunnel follows the switch: up while on, down once off."""

from __future__ import annotations

from typing import List, Optional

import pytest

from app.tray import tray
from src import cloudflared_runner, tunnel_switch


class _FakeProc:
    pid = 4242

    def __init__(self) -> None:
        self.returncode: Optional[int] = None

    def poll(self) -> Optional[int]:
        return self.returncode


@pytest.fixture
def tunnel(monkeypatch: pytest.MonkeyPatch, tmp_path) -> tray._Tunnel:
    spawned: List[_FakeProc] = []

    def spawn(*_args, **_kwargs) -> _FakeProc:
        proc = _FakeProc()
        spawned.append(proc)
        return proc

    def stop(proc: _FakeProc, _name: str) -> None:
        proc.returncode = 0

    monkeypatch.setattr(cloudflared_runner, "spawn_cloudflared", spawn)
    monkeypatch.setattr(cloudflared_runner, "stop_process", stop)
    monkeypatch.setattr(cloudflared_runner, "start_log_pump", lambda *_a: None)
    monkeypatch.setattr(cloudflared_runner, "read_tunnel_hostname", lambda _p: "ocr.example.com")
    monkeypatch.setattr(cloudflared_runner, "read_auth_token", lambda: "")
    monkeypatch.setattr(tray, "TUNNEL_URL_FILE", tmp_path / "last_tunnel_url.txt")
    t = tray._Tunnel()
    t.spawned = spawned  # type: ignore[attr-defined]
    return t


def _switch(monkeypatch: pytest.MonkeyPatch, on: bool) -> None:
    monkeypatch.setattr(tunnel_switch, "tunnel_wanted", lambda: on)


def test_boot_with_switch_off_starts_nothing(tunnel, monkeypatch) -> None:
    _switch(monkeypatch, False)
    tunnel.reconcile()
    assert tunnel.spawned == [] and not tunnel.running()


def test_switch_on_then_off_starts_then_stops(tunnel, monkeypatch) -> None:
    _switch(monkeypatch, True)
    tunnel.reconcile()
    assert tunnel.running() and len(tunnel.spawned) == 1
    tunnel.reconcile()
    assert len(tunnel.spawned) == 1  # already up: no second cloudflared
    _switch(monkeypatch, False)
    tunnel.reconcile()
    assert not tunnel.running() and tunnel.spawned[0].returncode == 0


def test_a_crashed_tunnel_restarts_while_on(tunnel, monkeypatch) -> None:
    _switch(monkeypatch, True)
    tunnel.reconcile()
    tunnel.spawned[0].returncode = 1
    tunnel.reconcile()
    assert len(tunnel.spawned) == 2 and tunnel.running()


def test_a_failed_start_waits_before_retrying(tunnel, monkeypatch) -> None:
    def missing(*_a, **_k):
        raise cloudflared_runner.CloudflaredNotFound("no binary")

    monkeypatch.setattr(cloudflared_runner, "spawn_cloudflared", missing)
    monkeypatch.setattr(tray, "_notify", lambda *_a: None)
    calls = []
    monkeypatch.setattr(tray._Tunnel, "_start", lambda self: calls.append(1) or False)
    _switch(monkeypatch, True)
    tunnel.reconcile()
    tunnel.reconcile()
    assert calls == [1]


def test_boot_with_switch_off_clears_a_stale_tunnel_url(tunnel, monkeypatch) -> None:
    tray.TUNNEL_URL_FILE.write_text("https://ocr.example.com?token=x\n", encoding="utf-8")
    _switch(monkeypatch, False)
    tunnel.reconcile()
    assert not tray.TUNNEL_URL_FILE.exists()


def test_switch_off_clears_the_tunnel_url_it_wrote(tunnel, monkeypatch) -> None:
    _switch(monkeypatch, True)
    tunnel.reconcile()
    assert tray.TUNNEL_URL_FILE.exists()
    _switch(monkeypatch, False)
    tunnel.reconcile()
    assert not tray.TUNNEL_URL_FILE.exists()
