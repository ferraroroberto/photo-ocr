"""pytest fixtures shared across the test suite."""

from __future__ import annotations

# Standard library imports
import atexit
import io
import os
import shutil
import stat
import sys
import tempfile
import threading
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from PIL import Image

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

# The login password hash (src/password.py) is read on every login, so a run
# must never see the live config/app_password.json: point it at a file that
# does not exist. Assigned, not defaulted, so no outer value reaches the live
# file; servers the suite spawns inherit it.
_PASSWORD_DIR = Path(tempfile.mkdtemp(prefix="photo-ocr-password-"))
os.environ["APP_PASSWORD_FILE"] = str(_PASSWORD_DIR / "app_password.json")


def _force_remove(func, path, _exc) -> None:
    """``rmtree`` error hook (``onexc``): clear a read-only bit (Windows) and retry once."""
    os.chmod(path, stat.S_IWRITE)
    func(path)


# The directory is made at import, before any fixture exists, so the process
# exit is the only hook that sees every run (unit and e2e) end.
atexit.register(shutil.rmtree, _PASSWORD_DIR, onexc=_force_remove)

from app.webapp.server import create_app  # noqa: E402
from src.archive import SessionArchive  # noqa: E402
from src.js_bundle import JsBundleHost  # noqa: E402
from tests.unit.webapp._clients import PC_CLIENT  # noqa: E402


@pytest.fixture(autouse=True)
def _isolated_webapp_config(tmp_path_factory, monkeypatch) -> None:
    """Point webapp-config loading at a throwaway path.

    ``create_app()`` calls ``load_webapp_config()`` with no argument, so
    every API test would otherwise read the developer's real
    ``config/webapp_config.json`` — which carries a live ``auth_token``
    and would gate (401) every non-loopback request the TestClient
    makes. Isolating the path means tests build on clean
    ``WebappConfig()`` defaults regardless of local machine state.
    """
    import src.webapp_config as webapp_config

    isolated = tmp_path_factory.mktemp("webapp_cfg") / "webapp_config.json"
    monkeypatch.setattr(webapp_config, "DEFAULT_CONFIG_PATH", isolated)


@pytest.fixture(autouse=True)
def _isolated_runtime_data(tmp_path_factory, monkeypatch) -> None:
    """Point the app's runtime-data directory at a throwaway one.

    ``create_app()`` mounts the usage log over ``runtime_db_path("photo-ocr",
    ...)``; without this an API test that posts an event would write to the
    developer's real usage database.
    """
    monkeypatch.setenv(
        "PHOTO_OCR_DATA_DIR", str(tmp_path_factory.mktemp("runtime_data"))
    )


@pytest.fixture(autouse=True)
def _no_startup_update_fetch(monkeypatch) -> None:
    """Keep every test that enters the app's lifespan from running `git fetch`.

    The lifespan starts the startup update check on a thread; it would otherwise
    fetch this checkout's remote (network, and a pull when auto-update is on).
    """
    monkeypatch.setattr(
        "src.self_restart.inspect_update",
        lambda checkout, fetch=False: {"state": "up-to-date", "behind": 0, "ahead": 0},
    )


class _IdleBundleHost(JsBundleHost):
    """A bundle host whose lifespan start builds nothing."""

    def start(self) -> threading.Thread:
        return threading.Thread()


@pytest.fixture(autouse=True)
def _no_bundle_build(monkeypatch) -> None:
    """Keep every test that enters the app's lifespan from running esbuild.

    A build landing mid-test would change the served shell under it; the tests
    that want a bundle give the app their own host with a fake build.
    """
    monkeypatch.setattr("app.webapp.server.JsBundleHost", _IdleBundleHost)


@pytest.fixture
def client(tmp_path: Path):
    app = create_app()
    app.state.archive = SessionArchive(root=tmp_path / "archive")
    with TestClient(app, client=PC_CLIENT) as c:
        yield c


@pytest.fixture
def jpeg_bytes() -> bytes:
    """A tiny in-memory JPEG so image_utils has something to chew on."""
    img = Image.new("RGB", (128, 96), (200, 80, 40))
    buf = io.BytesIO()
    img.save(buf, format="JPEG", quality=85)
    return buf.getvalue()


@pytest.fixture
def png_bytes() -> bytes:
    img = Image.new("RGB", (64, 64), (40, 80, 200))
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


@pytest.fixture
def big_jpeg_bytes() -> bytes:
    """Above max_dim threshold so the downscale path runs."""
    img = Image.new("RGB", (3000, 2000), (100, 100, 100))
    buf = io.BytesIO()
    img.save(buf, format="JPEG", quality=85)
    return buf.getvalue()
