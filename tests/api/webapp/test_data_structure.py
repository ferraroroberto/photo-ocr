"""``GET /api/schema`` as this app mounts it: it reads the same two SQLite files
the app writes, behind the app's auth, sends no row and creates no file. The
reader itself is proven in project-scaffolding."""

from __future__ import annotations

import dataclasses
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.webapp.server import create_app
from src.archive import ARCHIVE_DIR_ENV
from tests.unit.webapp._clients import PC_CLIENT

_ROW_VALUE = "a-value-from-a-row"


@pytest.fixture
def folders(tmp_path, monkeypatch) -> tuple[Path, Path]:
    """The archive root (home of the search index) and the runtime-data folder."""
    archive_root, data_dir = tmp_path / "archive", tmp_path / "data"
    data_dir.mkdir()
    monkeypatch.setenv(ARCHIVE_DIR_ENV, str(archive_root))
    monkeypatch.setenv("PHOTO_OCR_DATA_DIR", str(data_dir))
    return archive_root, data_dir


def _files(*folders: Path) -> dict[Path, bytes]:
    return {path: path.read_bytes() for folder in folders for path in folder.rglob("*") if path.is_file()}


def test_a_database_not_written_yet_reads_unknown_and_stays_absent(folders) -> None:
    with TestClient(create_app(), client=PC_CLIENT) as client:
        databases = client.get("/api/schema").json()["databases"]
    assert [(d["id"], d["state"], d["reason"], d["tables"]) for d in databases] == [
        ("search", "unknown", "missing", None),
        ("usage", "unknown", "missing", None),
    ]
    assert _files(*folders) == {}


def test_both_databases_are_read_with_no_row_and_no_new_file(folders) -> None:
    app = create_app()
    with TestClient(app, client=PC_CLIENT) as client:
        index = app.state.archive.index
        index.index_session("a-session", "2026-01-01T00:00:00", _ROW_VALUE)
        index.close()
        posted = client.post("/api/usage/events", json={
            "session_id": "0f0f0f0f-0000-4000-8000-000000000000",
            "device_class": "phone",
            "os_class": "ios",
            "events": [{"kind": "view", "id": _ROW_VALUE}],
        })
        assert posted.is_success, posted.text
        before = _files(*folders)
        assert {path.name for path in before} >= {"index.sqlite", "usage.sqlite3"}
        reply = client.get("/api/schema")

    assert reply.status_code == 200 and reply.headers["cache-control"] == "no-store"
    search, usage = reply.json()["databases"]
    assert (search["label"], search["state"], usage["label"], usage["state"]) == (
        "Search index", "ok", "Usage log", "ok",
    )
    assert "sessions" in [table["name"] for table in search["tables"]]
    assert "events" in [table["name"] for table in usage["tables"]]
    assert _ROW_VALUE not in reply.text and str(folders[0].parent.name) not in reply.text
    assert _files(*folders) == before


def test_the_route_needs_the_token(folders) -> None:
    app = create_app()
    app.state.webapp_config = dataclasses.replace(app.state.webapp_config, auth_token="invented-token")
    with TestClient(app) as client:
        assert client.get("/api/schema").status_code == 401
        assert client.get("/api/schema", headers={"Authorization": "Bearer invented-token"}).status_code == 200
