"""The tunnel switch file: only an unexpired ``{"on": true}`` opens the tunnel."""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from src import tunnel_switch

NOW = datetime(2026, 12, 17, 20, 0, tzinfo=timezone.utc)


def _switch(tmp_path: Path, body: object) -> Path:
    path = tmp_path / "tunnel_switch.json"
    path.write_text(body if isinstance(body, str) else json.dumps(body), encoding="utf-8")
    return path


def test_missing_file_is_off(tmp_path: Path) -> None:
    assert tunnel_switch.tunnel_wanted(tmp_path / "nope.json", NOW) is False


def test_on_without_until_is_on(tmp_path: Path) -> None:
    assert tunnel_switch.tunnel_wanted(_switch(tmp_path, {"on": True}), NOW) is True


@pytest.mark.parametrize("body", [{"on": False}, {"on": "true"}, {"on": 1}, [], "not json", {}])
def test_anything_but_on_true_is_off(tmp_path: Path, body: object) -> None:
    assert tunnel_switch.tunnel_wanted(_switch(tmp_path, body), NOW) is False


def test_until_in_the_future_is_on(tmp_path: Path) -> None:
    until = (NOW + timedelta(hours=2)).isoformat()
    assert tunnel_switch.tunnel_wanted(_switch(tmp_path, {"on": True, "until": until}), NOW) is True


def test_until_passed_is_off(tmp_path: Path) -> None:
    until = (NOW - timedelta(seconds=1)).isoformat()
    assert tunnel_switch.tunnel_wanted(_switch(tmp_path, {"on": True, "until": until}), NOW) is False


@pytest.mark.parametrize("until", ["soon", "2026-12-17T22:00:00"])
def test_unreadable_or_naive_until_is_off(tmp_path: Path, until: str) -> None:
    assert tunnel_switch.tunnel_wanted(_switch(tmp_path, {"on": True, "until": until}), NOW) is False
