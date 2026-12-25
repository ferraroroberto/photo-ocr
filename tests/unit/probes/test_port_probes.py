"""The two loopback listener probes, pinned per platform by a fake socket.

``connect_ex`` returns an errno that differs by OS, and the gate runs on Windows
only, so each platform's codes are fed through a stand-in for the ``socket``
module. A closed loopback port reads as a refusal on darwin and linux, but on
win32 the 0.2 s probe times out before the refusal arrives. Nothing here touches
the network.
"""

from __future__ import annotations

import socket
from types import SimpleNamespace
from typing import Callable

import pytest

from app.webapp import manager
from scripts import run_named_tunnel

PORT = 5000

# What a closed loopback port can return from `connect_ex` under a short timeout.
CLOSED_PORT_CODES: dict[str, tuple[int, ...]] = {
    "win32": (10035, 10061),  # WSAEWOULDBLOCK (timed out), WSAECONNREFUSED
    "darwin": (61, 35),  # ECONNREFUSED, EAGAIN (timed out)
    "linux": (111, 11),  # ECONNREFUSED, EAGAIN (timed out)
}
CLOSED_CASES = [
    pytest.param(code, id=f"{platform}-{code}")
    for platform, codes in CLOSED_PORT_CODES.items()
    for code in codes
]


def _manager_probe(port: int) -> bool:
    config = manager.WebappManagerConfig(host="0.0.0.0", port=port)
    return manager.WebappManager(config).is_port_in_use()


PROBES = [
    pytest.param(manager, _manager_probe, id="webapp-manager"),
    pytest.param(run_named_tunnel, run_named_tunnel._have_listener, id="named-tunnel"),
]


def _fake_socket(monkeypatch: pytest.MonkeyPatch, module: object, code: int) -> list[tuple]:
    """Swap the probe module's ``socket`` for one whose connect returns ``code``."""
    calls: list[tuple] = []

    class FakeSocket:
        def __init__(self, *_args: object) -> None:
            self.timeout: float | None = None

        def __enter__(self) -> "FakeSocket":
            return self

        def __exit__(self, *_exc: object) -> None:
            return None

        def settimeout(self, value: float) -> None:
            self.timeout = value

        def connect_ex(self, address: tuple[str, int]) -> int:
            calls.append((address, self.timeout))
            return code

    fake = SimpleNamespace(
        socket=FakeSocket, AF_INET=socket.AF_INET, SOCK_STREAM=socket.SOCK_STREAM
    )
    monkeypatch.setattr(module, "socket", fake)
    return calls


@pytest.mark.parametrize("module, probe", PROBES)
@pytest.mark.parametrize("platform", CLOSED_PORT_CODES)
def test_an_accepted_connect_is_a_listener(
    monkeypatch: pytest.MonkeyPatch, platform: str, module: object, probe: Callable[[int], bool]
) -> None:
    calls = _fake_socket(monkeypatch, module, 0)
    assert probe(PORT) is True
    # Dialled on loopback (never the 0.0.0.0 bind address) under a bounded wait.
    assert calls == [(("127.0.0.1", PORT), 0.2)]


@pytest.mark.parametrize("module, probe", PROBES)
@pytest.mark.parametrize("code", CLOSED_CASES)
def test_any_platform_error_code_is_no_listener(
    monkeypatch: pytest.MonkeyPatch, code: int, module: object, probe: Callable[[int], bool]
) -> None:
    _fake_socket(monkeypatch, module, code)
    assert probe(PORT) is False


@pytest.mark.parametrize("platform", CLOSED_PORT_CODES)
def test_a_specific_bind_host_is_dialled_as_is(
    monkeypatch: pytest.MonkeyPatch, platform: str
) -> None:
    calls = _fake_socket(monkeypatch, manager, 0)
    config = manager.WebappManagerConfig(host="192.0.2.10", port=PORT)
    assert manager.WebappManager(config).is_port_in_use() is True
    assert calls == [(("192.0.2.10", PORT), 0.2)]


@pytest.mark.parametrize(
    ("host", "dialled"), [("0.0.0.0", "127.0.0.1"), ("192.0.2.10", "192.0.2.10")]
)
def test_the_health_probe_dials_only_the_configured_host_and_port(
    monkeypatch: pytest.MonkeyPatch, host: str, dialled: str
) -> None:
    # The `security-exempt:` on the probe holds only while its URL is built from the manager's own config.
    urls: list[str] = []

    def get(url: str, **_kwargs: object) -> SimpleNamespace:
        urls.append(url)
        return SimpleNamespace(status_code=503)

    config = manager.WebappManagerConfig(host=host, port=PORT)
    probe = manager.WebappManager(config)
    monkeypatch.setattr(probe._session, "get", get)
    assert probe.is_reachable() is False
    assert urls == [f"{scheme}://{dialled}:{PORT}/healthz" for scheme in ("https", "http")]


def test_the_default_bind_stays_reachable_from_other_devices() -> None:
    # The phone reaches the app over LAN or Tailscale; a loopback default would cut it off.
    assert manager.load_config().host == "0.0.0.0"
    assert manager.WebappManagerConfig().host == "0.0.0.0"
