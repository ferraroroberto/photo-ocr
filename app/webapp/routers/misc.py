"""Unauthenticated entry points: page boot, liveness probe, the
build-identity endpoint, and the share-sheet target's worker and fallback."""

from __future__ import annotations

# Standard library imports
import hashlib
import logging

# Third-party imports
from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response

# Local imports
from app.webapp.routers._helpers import BUILD_INFO, STATIC_DIR
from src.health_routes import health_router
from src.js_bundle import BUNDLE_DIR

logger = logging.getLogger(__name__)

router = APIRouter()
# The fleet's standard liveness and build identity routes (vendored).
# term-app-exempt: this app's fixed identifier
router.include_router(health_router(service="photo-ocr-webapp", identity=BUILD_INFO.as_dict()))

_INDEX_CACHE_CONTROL = "no-cache, must-revalidate"

# A test that imports a live module by its URL needs the page on the separate
# modules, or the page and the test hold two instances of it. Setting this
# cookie to "1" serves them.
UNBUNDLED_COOKIE = "unbundled"

# The manifest's share_target action. sw.js answers this POST in the browser;
# the route below only sees it when no worker was active to take it.
SHARE_TARGET_PATH = "/share-target"


def _entry_etag(html: str) -> str:
    """Weak validator for the stamped entry document.

    Weak because the bytes on the wire vary with ``Content-Encoding``.
    Derived from the stamped body *and* the build fingerprint, so any edit
    or new build changes it.
    """
    digest = hashlib.sha256(BUILD_INFO.fingerprint().encode("utf-8"))
    digest.update(html.encode("utf-8"))
    return f'W/"{digest.hexdigest()[:20]}"'


def _if_none_match_hits(header: str, etag: str) -> bool:
    """RFC 9110 weak comparison of ``If-None-Match`` against ``etag``."""
    header = header.strip()
    if not header:
        return False
    if header == "*":
        return True
    ours = etag.removeprefix("W/")
    return any(
        candidate.strip().removeprefix("W/") == ours
        for candidate in header.split(",")
    )


@router.get("/")
async def index(request: Request) -> Response:
    index_path = STATIC_DIR / "index.html"
    if not index_path.exists():
        raise HTTPException(status_code=500, detail="index.html missing")
    # Stamp the asset URLs with the build fleet hash and force the entry
    # document to revalidate, so a tray restart after an edit is always
    # picked up — no stale iOS PWA cache. The ETag lets that revalidation
    # answer 304 with no body when nothing changed.
    host = request.app.state.js_bundle
    if host.bundle is not None:
        BUILD_INFO.add_assets(
            f"{BUNDLE_DIR}/{name}" for name in host.bundle.files if name.endswith(".js")
        )
    shell = host.render_shell(
        index_path.read_text(encoding="utf-8"),
        bundled=request.cookies.get(UNBUNDLED_COOKIE) != "1",
    )
    html = BUILD_INFO.stamp_html(shell)
    headers = {
        "Cache-Control": _INDEX_CACHE_CONTROL,
        "ETag": _entry_etag(html),
    }
    if _if_none_match_hits(request.headers.get("if-none-match", ""), headers["ETag"]):
        return Response(status_code=304, headers=headers)
    return HTMLResponse(html, headers=headers)


@router.get("/sw.js")
async def service_worker() -> Response:
    """The share-target worker, served from the root so its scope covers
    ``/`` and the share action (a worker under ``/static/`` could not)."""
    sw_path = STATIC_DIR / "sw.js"
    if not sw_path.exists():
        raise HTTPException(status_code=404, detail="sw.js missing")
    return Response(
        sw_path.read_text(encoding="utf-8"),
        media_type="text/javascript",
        headers={"Cache-Control": _INDEX_CACHE_CONTROL},
    )


@router.post(SHARE_TARGET_PATH)
async def share_target_fallback() -> RedirectResponse:
    """A share the worker never saw: send the phone to the app with a notice.

    Unauthenticated (the share sheet sends no bearer token), so the body is
    never read or stored: the photos only ever enter a take through the
    page's own authenticated upload.
    """
    logger.info("ℹ️  share-target POST reached the server: no service worker took it")
    return RedirectResponse("/?share-target=missed", status_code=303)
