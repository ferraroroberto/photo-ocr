"""FastAPI webapp — mobile-first photo OCR.

Routes live in ``app/webapp/routers/``; the maintained route contract is
``docs/consuming-the-session-api.md``.

The lifespan hook prunes sessions older than the configured retention
window, settles extract jobs interrupted by a restart, and reconciles the
search index on every boot.
"""

from __future__ import annotations

# Standard library imports
import asyncio
import logging
import mimetypes
import os
import threading
import weakref
from contextlib import asynccontextmanager
from pathlib import Path

# Third-party imports
from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles
from starlette.responses import Response
from starlette.types import Scope

# Local imports
from app.webapp.login_alert import build_login_lockout
from app.webapp.middleware import BearerTokenMiddleware, require_authenticated
from app.webapp.routers import auth, config, misc, search, sessions
from app.webapp.routers._helpers import BUILD_INFO, STATIC_DIR
from app.webapp.security_headers import SecurityHeadersMiddleware
from src.app_config import load_app_config
from src.archive import SessionArchive
from src.compression import StreamSafeGZipMiddleware
from src.extract_job import settle_interrupted_extracts
from src.js_bundle import BUNDLE_DIR, JsBundleHost
from src.ocr_client import OcrClient
from src.request_timing import RequestTimingMiddleware, default_executor
from src.runtime_data import runtime_data_dir, runtime_db_path
from src.schema_routes import SchemaDatabase, schema_router
from src.security_routes import security_router
from src.self_restart import TRAY_RESTART, RestartTarget, restart_router
from src.usage_log import usage_router
from src.webapp_config import WebappConfig, load_webapp_config, update_webapp_config

logger = logging.getLogger(__name__)

# Hash-stamped assets get a one-year immutable cache: the fleet hash in
# the query string makes the URL change on every edit, so a stale copy
# can never be served. Icons + manifest revalidate daily — they almost
# never change but we don't want a year of staleness either.
_LONG_CACHE = "public, max-age=31536000, immutable"
_DAY_CACHE = "public, max-age=86400"
_IMMUTABLE_SUFFIXES = frozenset({".js", ".css"})
_DAILY_SUFFIXES = frozenset({".webmanifest", ".png", ".ico"})


# static-mount-exempt: this repo's own static mount; moving it to static_mount.py is its own change
class CachingStaticFiles(StaticFiles):
    """``StaticFiles`` with per-file ``Cache-Control`` + JS-import stamping.

    Starlette's mount serves every file with only ``ETag`` /
    ``Last-Modified``, leaving iOS Safari free to heuristic-cache. This
    subclass stamps an explicit policy keyed on the suffix, and rewrites
    each served ``.js`` module's relative ``import`` URLs to carry the
    build fleet hash — so an edit to any module busts the whole graph.
    """

    def file_response(
        self,
        full_path: "os.PathLike[str]",
        stat_result: os.stat_result,
        scope: Scope,
        status_code: int = 200,
    ) -> Response:
        path = Path(full_path)
        suffix = path.suffix.lower()

        if suffix == ".js":
            try:
                body = path.read_text(encoding="utf-8")
            except OSError:
                return super().file_response(
                    full_path, stat_result, scope, status_code
                )
            media_type, _ = mimetypes.guess_type(str(path))
            return Response(
                content=BUILD_INFO.stamp_js(body),
                status_code=status_code,
                media_type=media_type or "text/javascript",
                headers={"Cache-Control": _LONG_CACHE},
            )

        response = super().file_response(
            full_path, stat_result, scope, status_code
        )
        if suffix in _IMMUTABLE_SUFFIXES:
            response.headers["Cache-Control"] = _LONG_CACHE
        elif suffix in _DAILY_SUFFIXES:
            response.headers["Cache-Control"] = _DAY_CACHE
        return response


@asynccontextmanager
async def _lifespan(app: FastAPI):
    """Startup: prune archive older than retention window. Shutdown: close clients."""
    cfg: WebappConfig = app.state.webapp_config
    archive: SessionArchive = app.state.archive
    # Same size as the loop's own default pool, but timed: Server-Timing then
    # shows queueing for work that has no named pool.
    asyncio.get_running_loop().set_default_executor(default_executor())
    # Bundles the ES modules on its own thread: a cold build downloads esbuild,
    # so start-up never waits on it and the page loads module by module till it lands.
    app.state.js_bundle.start()
    try:
        removed = archive.cleanup_older_than(cfg.history_retention_days)
        if removed:
            logger.info(f"🧹 Pruned {removed} old sessions on boot")
    except Exception as exc:  # noqa: BLE001 — never block startup
        logger.warning(f"⚠️  Archive prune failed: {exc}")

    # No extract job survives a restart: settle takes left mid-run so they
    # don't read as running forever.
    try:
        settled = settle_interrupted_extracts(archive)
        if settled:
            logger.info(f"🧹 Settled {settled} interrupted extract(s) on boot")
    except Exception as exc:  # noqa: BLE001 — never block startup
        logger.warning(f"⚠️  Interrupted-extract sweep failed: {exc}")

    # Rebuild any search-index rows missing from disk. Idempotent and
    # cheap; keeps extracted.txt canonical — the index can be deleted at
    # any time and is restored here on the next boot.
    if cfg.search_enabled:
        try:
            archive.reconcile_index()
        except Exception as exc:  # noqa: BLE001 — never block startup
            logger.warning(f"⚠️  Search-index reconcile failed: {exc}")

    # This app passes its own lifespan, and whether an included router's startup
    # handlers still run then depends on the FastAPI version. Run the restart
    # router's (the once-per-start update check, idempotent) here so
    # /api/restart/startup-check never reads "not-started" for good.
    for handler in app.state.restart_router.on_startup:
        handler()

    yield

    try:
        app.state.ocr_client.close()
    except Exception:
        pass


def _mount_restart(app: FastAPI) -> None:
    """The build readout's restart sheet: runs this repo's own `tray.bat --restart`.

    Behind the same bearer gate as every other /api write (loopback bypasses it).
    """
    router = restart_router(
        targets=[RestartTarget("app", "Restart app", TRAY_RESTART)],
        startup_target="app",
        status_dir=runtime_data_dir("photo-ocr") / "restart",  # term-app-exempt: this app's fixed identifier
        guard=require_authenticated,
    )
    app.include_router(router)
    app.state.restart_router = router


def _mount_data_structure(app: FastAPI, index_db: Path, usage_db: Path) -> None:
    """Settings > Data structure: the vendored ``GET /api/schema`` over the app's
    two SQLite files. Structure only, never a row, and a file that is not there
    yet reads Unknown rather than being created.
    """
    app.include_router(schema_router(
        [
            SchemaDatabase("search", "Search index", index_db),
            SchemaDatabase("usage", "Usage log", usage_db),
        ],
        guard=require_authenticated,
    ))


def _mount_security(app: FastAPI) -> None:
    """Settings > Security: the vendored ``GET``/``POST /api/security/password``.

    A new password needs no restart, since every login reads the stored hash.
    Sign-in from another device hands out ``auth_token``, so a first password
    also creates one.
    """

    def _store_access_token(token: str) -> None:
        app.state.webapp_config = update_webapp_config(auth_token=token)

    app.include_router(security_router(
        guard=require_authenticated,
        restart_needed=lambda: False,
        legacy=lambda: app.state.webapp_config.auth_password,
        read_access_token=lambda: app.state.webapp_config.auth_token,
        store_access_token=_store_access_token,
    ))


def create_app() -> FastAPI:
    """Build the FastAPI app — wired with all dependencies."""
    app_config = load_app_config()
    webapp_cfg = load_webapp_config()
    archive = SessionArchive()
    ocr_client = OcrClient(webapp_cfg.llm_hub_url)

    auth.ensure_auth_log_handler()
    if not webapp_cfg.auth_token.strip():
        logger.error(
            "❌ no auth_token configured: only this PC (loopback) is served and every "
            "other device is refused; save a password in Settings › Security to let them in"
        )

    app = FastAPI(
        title="Photo OCR",
        version="0.1.0",
        lifespan=_lifespan,
    )

    # Read the token from app.state on every request so a /api/config
    # patch that rotates it takes effect without a restart.
    app.add_middleware(
        BearerTokenMiddleware,
        get_token=lambda: getattr(app.state.webapp_config, "auth_token", ""),
    )
    # Outside the auth gate, so its 401 and 403 carry the headers too.
    app.add_middleware(SecurityHeadersMiddleware)
    # Wraps the auth gate, so Server-Timing and the slow-request log cover a 401
    # too. It sits just inside compression, which must stay outermost. No budget
    # classes are declared.
    app.add_middleware(RequestTimingMiddleware)
    # Registered last so it is the outermost layer: a 401 or a bodyless
    # response from the auth gate passes through it unchanged. The app has no
    # stream endpoint and its photos are image/jpeg, which it skips by type.
    app.add_middleware(StreamSafeGZipMiddleware, bypass_paths=())

    app.state.app_config = app_config
    app.state.webapp_config = webapp_cfg
    app.state.archive = archive
    app.state.ocr_client = ocr_client
    app.state.login_lockout = build_login_lockout(webapp_cfg)
    app.state.extract_tasks = {}
    app.state.extract_lock = threading.Lock()
    app.state.session_locks = weakref.WeakValueDictionary()

    if STATIC_DIR.exists():
        # Registered before the mount, which would otherwise answer /static/js-bundle/*.
        @app.get(f"/static/{BUNDLE_DIR}/{{name}}", include_in_schema=False)
        async def js_bundle_file(name: str) -> Response:
            hit = app.state.js_bundle.file(name)
            if hit is None:
                return Response(status_code=404)
            return Response(hit[0], media_type=hit[1], headers={"Cache-Control": _LONG_CACHE})

        app.mount(
            "/static",
            CachingStaticFiles(directory=str(STATIC_DIR)),
            name="static",
        )

    logger.info(
        f"ℹ️  webapp build {BUILD_INFO.git_sha} "
        f"(fleet {BUILD_INFO.fleet_hash}) built {BUILD_INFO.built_at}"
    )

    app.include_router(misc.router)
    app.include_router(config.router)
    app.include_router(auth.router)
    app.include_router(sessions.router)
    app.include_router(search.router)
    # Local-only view/tap log (vendored). The bearer middleware above already
    # gates /api/usage/* (loopback bypass, token otherwise), so no extra
    # dependency is needed; the DB lives in the runtime-data root, not the repo.
    # term-app-exempt: this app's fixed identifier
    usage_db = runtime_db_path("photo-ocr", "usage.sqlite3", create=True)
    # The bundle's cache lives beside the app's other runtime data, never in a code folder.
    app.state.js_bundle = JsBundleHost(
        STATIC_DIR, usage_db.parent / BUNDLE_DIR, BUILD_INFO.fleet_hash
    )
    app.include_router(usage_router(usage_db))
    # The index path comes from the archive that writes it: it moves with the
    # archive root, and asking for it touches no disk.
    _mount_data_structure(app, archive.index.db_path, usage_db)
    _mount_restart(app)
    _mount_security(app)

    return app


# Module-level app for `uvicorn app.webapp.server:app`.
app = create_app()
