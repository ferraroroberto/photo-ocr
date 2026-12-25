"""Tests for the bearer-token middleware + /api/login.

Note: starlette's TestClient uses ``"testclient"`` as ``request.client.host``,
not ``127.0.0.1``. That means TestClient-driven calls *never* hit the
middleware's loopback bypass — perfect for verifying the gate kicks in,
but the loopback bypass itself is tested by monkey-patching the loopback
set so the TestClient host counts as loopback for one assertion.
"""

from __future__ import annotations

import logging
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.webapp.server import create_app
from src import password
from src.archive import SessionArchive
from src.webapp_config import WebappConfig
from tests.unit.webapp._clients import PC_CLIENT


def _set_token(app, *, token: str = "", password: str = "") -> None:
    cfg = app.state.webapp_config
    new_cfg = WebappConfig(
        ocr_model_default=cfg.ocr_model_default,
        ocr_models_available=cfg.ocr_models_available,
        ocr_prompt_default=cfg.ocr_prompt_default,
        llm_hub_url=cfg.llm_hub_url,
        history_retention_days=cfg.history_retention_days,
        max_photos_per_session=cfg.max_photos_per_session,
        max_photo_dimension_px=cfg.max_photo_dimension_px,
        auth_token=token,
        auth_password=password,
    )
    app.state.webapp_config = new_cfg


@pytest.fixture
def app_with_archive(tmp_path: Path):
    app = create_app()
    app.state.archive = SessionArchive(root=tmp_path / "archive")
    return app


def test_no_token_serves_only_the_pc(app_with_archive) -> None:
    """With no token configured, a server bound beyond loopback must not serve
    another device, a tunnelled caller included; the PC itself still works."""
    with TestClient(app_with_archive) as remote:
        r = remote.get("/api/config")
        assert r.status_code == 401
        assert "no access token configured" in r.json()["detail"]
        assert remote.get("/api/config?token=").status_code == 401
        assert remote.get("/api/config", headers={"Authorization": "Bearer "}).status_code == 401
        assert remote.get("/healthz").status_code == 200
    with TestClient(app_with_archive, client=PC_CLIENT) as pc:
        assert pc.get("/api/config").status_code == 200
        tunnelled = pc.get("/api/config", headers={"Cf-Connecting-IP": "203.0.113.9"})
        assert tunnelled.status_code == 401


def test_startup_says_when_no_token_is_configured(caplog) -> None:
    with caplog.at_level(logging.ERROR, logger="app.webapp.server"):
        create_app()
    assert "❌ no auth_token configured: only this PC (loopback) is served" in caplog.text


def test_loopback_bypasses_token(app_with_archive) -> None:
    """A loopback caller with no forwarding header is this PC: no token needed."""
    _set_token(app_with_archive, token="secret")
    with TestClient(app_with_archive, client=PC_CLIENT) as client:
        r = client.get("/api/config")
        assert r.status_code == 200


def test_non_loopback_requires_token(app_with_archive) -> None:
    """TestClient host is non-loopback by default → 401 without token."""
    _set_token(app_with_archive, token="secret")
    with TestClient(app_with_archive) as client:
        r = client.get("/api/config")
        assert r.status_code == 401
        assert "missing or invalid" in r.json()["detail"].lower()


def test_non_loopback_with_valid_token(app_with_archive) -> None:
    _set_token(app_with_archive, token="secret")
    with TestClient(app_with_archive) as client:
        r = client.get(
            "/api/config", headers={"Authorization": "Bearer secret"}
        )
        assert r.status_code == 200


def test_non_loopback_token_in_query_string_is_not_a_credential(app_with_archive) -> None:
    """A token in the URL never admits an API call: a URL lands in logs, history and Referer."""
    _set_token(app_with_archive, token="secret")
    with TestClient(app_with_archive) as client:
        assert client.get("/api/config?token=secret").status_code == 401
        ok = client.get("/api/config", headers={"Authorization": "Bearer secret"})
        assert ok.status_code == 200


def test_every_response_carries_the_security_headers(app_with_archive) -> None:
    """The page, an API answer and the auth gate's own 401 are all hardened."""
    _set_token(app_with_archive, token="secret")
    with TestClient(app_with_archive) as client:
        page = client.get("/")
        refused = client.get("/api/config")
        for response in (page, refused):
            assert response.headers["x-frame-options"] == "DENY"
            assert response.headers["x-content-type-options"] == "nosniff"
            assert response.headers["referrer-policy"] == "same-origin"
        assert refused.status_code == 401


def test_healthz_always_exempt(app_with_archive) -> None:
    _set_token(app_with_archive, token="secret")
    with TestClient(app_with_archive) as client:
        r = client.get("/healthz")
        assert r.status_code == 200


def test_login_503_when_no_password_configured(app_with_archive) -> None:
    _set_token(app_with_archive, token="secret", password="")
    with TestClient(app_with_archive) as client:
        r = client.post("/api/login", json={"password": "anything"})
        assert r.status_code == 503


def test_login_401_on_wrong_password(app_with_archive) -> None:
    _set_token(app_with_archive, token="secret", password="hunter2")
    with TestClient(app_with_archive) as client:
        r = client.post("/api/login", json={"password": "wrong"})
        assert r.status_code == 401


def test_login_200_returns_token(app_with_archive) -> None:
    _set_token(app_with_archive, token="secret", password="hunter2")
    with TestClient(app_with_archive) as client:
        r = client.post("/api/login", json={"password": "hunter2"})
        assert r.status_code == 200
        assert r.json()["token"] == "secret"


def test_stored_hash_replaces_the_legacy_password(app_with_archive, tmp_path, monkeypatch) -> None:
    monkeypatch.setenv(password.ENV_VAR, str(tmp_path / "app_password.json"))
    password.set_password("43214321")
    _set_token(app_with_archive, token="secret", password="hunter2")
    with TestClient(app_with_archive) as client:
        assert client.post("/api/login", json={"password": "43214321"}).json()["token"] == "secret"
        assert client.post("/api/login", json={"password": "hunter2"}).status_code == 401


def test_loopback_with_tunnel_header_requires_token(app_with_archive) -> None:
    """A loopback request carrying the tunnel's client header came through the
    tunnel, so the loopback bypass must not admit it without the token."""
    _set_token(app_with_archive, token="secret")
    with TestClient(app_with_archive, client=PC_CLIENT) as client:
        tunnelled = {"Cf-Connecting-IP": "203.0.113.9"}
        assert client.get("/api/config", headers=tunnelled).status_code == 401
        r = client.get(
            "/api/config", headers={**tunnelled, "Authorization": "Bearer secret"}
        )
        assert r.status_code == 200


@pytest.mark.parametrize(
    "header",
    [
        {"X-Forwarded-For": "203.0.113.9"},
        {"Forwarded": "for=203.0.113.9"},
        {"X-Forwarded-Host": "app.example"},
        {"X-Real-IP": "203.0.113.9"},
        {"True-Client-IP": "203.0.113.9"},
        {"Tailscale-Funnel-Request": "?1"},
        {"Tailscale-User-Login": "someone@example.com"},
    ],
)
def test_loopback_with_a_forwarding_header_is_not_this_pc(app_with_archive, header) -> None:
    """A proxy on this machine connects from loopback too; the header it stamps
    on what it forwards says the caller is someone else, so the token is needed."""
    _set_token(app_with_archive, token="secret")
    with TestClient(app_with_archive, client=PC_CLIENT) as client:
        assert client.get("/api/config", headers=header).status_code == 401
        r = client.get("/api/config", headers={**header, "Authorization": "Bearer secret"})
        assert r.status_code == 200


def test_exempt_paths_match_whole_not_by_prefix(app_with_archive) -> None:
    """Only ``/static/`` is a mount; any other exempt path is one exact route, so
    a path that merely starts with it still needs the token."""
    _set_token(app_with_archive, token="secret")
    with TestClient(app_with_archive) as client:
        assert client.get("/healthz").status_code == 200
        assert client.get("/healthzX").status_code == 401
        assert client.get("/healthz/detail").status_code == 401


def test_cross_origin_write_refused_on_tokenless_path(app_with_archive) -> None:
    """A loopback caller needs no token, so another site's page open in the PC's
    browser must not be able to send it a form-style write."""
    _set_token(app_with_archive, token="secret")
    foreign = {"Origin": "https://evil.example", "Content-Type": "text/plain"}
    with TestClient(app_with_archive, client=PC_CLIENT) as client:
        assert client.post("/api/usage/events", headers=foreign, content="{}").status_code == 403
        r = client.post(
            "/api/sessions/no-such/photos",
            headers={"Origin": "null"},
            files={"files": ("a.jpg", b"x", "image/jpeg")},
        )
        assert r.status_code == 403
        assert client.get("/api/config", headers=foreign).status_code == 200
        same = {"Origin": "http://testserver", "Content-Type": "text/plain"}
        assert client.post("/api/usage/events", headers=same, content="{}").status_code != 403
        assert client.post("/api/usage/events", content="{}").status_code != 403


def test_cross_origin_write_refused_with_no_token_configured(app_with_archive) -> None:
    with TestClient(app_with_archive, client=PC_CLIENT) as client:
        r = client.post(
            "/api/sessions",
            headers={"Origin": "https://evil.example", "Content-Type": "text/plain"},
            content="{}",
        )
        assert r.status_code == 403


def test_token_bearing_write_is_not_origin_checked(app_with_archive) -> None:
    """A remote caller with the token keeps working whatever origin its page names."""
    _set_token(app_with_archive, token="secret")
    with TestClient(app_with_archive) as client:
        r = client.post(
            "/api/usage/events",
            headers={"Origin": "https://other.example", "Authorization": "Bearer secret",
                     "Content-Type": "text/plain"},
            content="{}",
        )
        assert r.status_code != 403
