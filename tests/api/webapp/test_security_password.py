"""Settings > Security's route, as this app mounts it: set a password, then sign
in with it. The route itself is vendored and tested in project-scaffolding.

TestClient calls come from ``testclient``, not loopback, so they count as
another device; ``pc`` calls as the PC itself, the one caller a fresh install
with no token serves.
"""

from __future__ import annotations

import logging
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.webapp.server import create_app
from src import password
from src.webapp_config import load_webapp_config
from tests.unit.webapp._clients import PC_CLIENT

_ROUTE = "/api/security/password"


@pytest.fixture
def app(tmp_path: Path, monkeypatch):
    # The suite shares one password file path; a test that stores a hash needs its own.
    monkeypatch.setenv(password.ENV_VAR, str(tmp_path / "app_password.json"))
    return create_app()


def test_a_password_saved_in_settings_signs_a_device_in(app, caplog) -> None:
    caplog.set_level(logging.DEBUG)
    with TestClient(app) as client, TestClient(app, client=PC_CLIENT) as pc:
        # No token yet: another device is refused until the PC sets a password.
        assert client.get(_ROUTE).status_code == 401
        assert pc.get(_ROUTE).json() == {"configured": False}

        saved = pc.post(_ROUTE, json={"password": "first-pass-7731"})
        assert saved.status_code == 200
        # No restart; and there was no token, so the save also made it.
        assert saved.json() == {"restart_needed": False, "access_token_created": True}
        token = load_webapp_config().auth_token
        assert token and app.state.webapp_config.auth_token == token

        # The same running app now gates other devices, and the password opens it.
        assert client.get("/api/config").status_code == 401
        assert client.post("/api/login", json={"password": "wrong"}).status_code == 401
        signed_in = client.post("/api/login", json={"password": "first-pass-7731"})
        assert signed_in.json() == {"token": token}

        # Changing it needs that token, and keeps it.
        assert (
            client.post(_ROUTE, json={"password": "second-pass-8842"}).status_code
            == 401
        )
        headers = {"Authorization": f"Bearer {token}"}
        changed = client.post(
            _ROUTE, json={"password": "second-pass-8842"}, headers=headers
        )
        assert changed.json() == {
            "restart_needed": False,
            "access_token_created": False,
        }
        assert (
            client.post("/api/login", json={"password": "second-pass-8842"}).status_code
            == 200
        )
        assert client.get(_ROUTE, headers=headers).json() == {"configured": True}

        # The terminal setter writes the same store, so it still works beside the sheet.
        password.set_password("from-the-terminal-99")
        assert (
            client.post(
                "/api/login", json={"password": "from-the-terminal-99"}
            ).status_code
            == 200
        )

    for secret in (
        "first-pass-7731",
        "second-pass-8842",
        "from-the-terminal-99",
        token,
    ):
        assert secret not in caplog.text
        assert secret not in saved.text + changed.text
