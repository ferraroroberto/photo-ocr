"""Bearer-token / loopback auth middleware for the photo-ocr webapp."""

from __future__ import annotations

# Standard library imports
import hmac
import ipaddress
from typing import Callable
from urllib.parse import urlsplit

# Third-party imports
from fastapi import HTTPException, Request
from fastapi.responses import JSONResponse
from starlette.types import ASGIApp, Receive, Scope, Send

# Loopback addresses bypass the bearer-token gate so local probes keep
# working without carrying the token. Tunnel traffic is loopback too, so
# it is told apart by the tunnel's client header (see is_pc_itself).
# With no token configured, these are the only callers served at all.
_LOOPBACK_HOSTS = frozenset({"127.0.0.1", "::1", "localhost"})


def require_authenticated(request: Request) -> None:
    """Route dependency: refuse unless :class:`BearerTokenMiddleware` let this call in.

    The middleware marks a request it admitted by auth (the PC itself, or a
    matching token); the exempt paths (``/``, ``/static/*``,
    login) are admitted without that mark. A route that must never be reachable
    on an exempt path, such as the restart, depends on this so it cannot be
    mounted open, and an app built without the middleware refuses it too.
    """
    if not getattr(request.state, "auth_passed", False):
        raise HTTPException(status_code=401, detail="missing or invalid bearer token")


# Endpoints that must remain reachable without the token: liveness
# probes, the page boot (so the JS can pick up the token from ?token=
# and attach it to subsequent calls), /api/login so a device with no
# token can swap a password for the bearer token, and /api/version so
# the build line renders before the user has authenticated. /sw.js is a
# static script, and /share-target only redirects (it reads no body), so
# the share sheet, which sends no token, still lands in the app.
# /static/ is the one mount; every other entry is a single route matched
# whole, so a path that merely starts with it still needs the token.
_AUTH_EXEMPT_PREFIXES = ("/static/",)
_AUTH_EXEMPT_EXACT = frozenset(
    {"/", "/healthz", "/api/login", "/api/version", "/sw.js", "/share-target"}
)


# cloudflared connects to this app from loopback and names the real caller in
# this header, so it is the only client address a tunnelled request has.
_TUNNEL_CLIENT_HEADER = "cf-connecting-ip"
# Shared bucket for a tunnelled request whose header is not an IP address.
_UNPARSEABLE_TUNNEL_CLIENT = "tunnel-unknown"


def _socket_host(request: Request) -> str:
    return request.client.host if request.client else ""


def _tunnel_client(request: Request) -> str | None:
    """The real caller behind the tunnel, or None when this is not tunnel traffic.

    The header is believed only on a loopback socket: from any other peer it is
    just a header the caller chose.
    """
    if _socket_host(request) not in _LOOPBACK_HOSTS:
        return None
    raw = request.headers.get(_TUNNEL_CLIENT_HEADER)
    if raw is None:
        return None
    try:
        return ipaddress.ip_address(raw.strip()).compressed
    except ValueError:
        return _UNPARSEABLE_TUNNEL_CLIENT


def client_address(request: Request) -> str:
    """The address login attempts are keyed and logged on: the tunnel's
    client when there is one, else the socket peer."""
    return _tunnel_client(request) or _socket_host(request) or "?"


def is_pc_itself(request: Request) -> bool:
    """True for a caller on this machine, not one the tunnel forwarded.

    A loopback socket alone proves nothing: every public request through the
    tunnel arrives that way, so it also must not carry the tunnel's client header.
    """
    return _socket_host(request) in _LOOPBACK_HOSTS and (
        request.headers.get(_TUNNEL_CLIENT_HEADER) is None
    )


_SAFE_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})


def is_cross_origin_write(request: Request) -> bool:
    """True for a browser write whose page came from another origin.

    The PC itself is admitted without a credential, so a page on another site open in a browser that can
    reach the app could otherwise send it a form-style write that needs no CORS
    preflight. Browsers name the page's origin on every such write; scripts and
    the tray send no ``Origin`` and are not affected.
    """
    if request.method in _SAFE_METHODS:
        return False
    origin = request.headers.get("origin")
    if origin is None:
        return False
    host = request.headers.get("host") or request.url.netloc
    return urlsplit(origin).netloc.lower() != host.lower()


class BearerTokenMiddleware:
    """Require Authorization: Bearer <token> on API endpoints.

    Behaviour matches voice-transcriber's gate:

    - Loopback callers bypass, unless they carry the tunnel's client header.
    - Empty configured token → every other caller is refused, so a server
      bound beyond loopback never serves without auth.
    - A write admitted without a token (loopback) from a page of another
      origin is refused (``is_cross_origin_write``); the exempt paths are
      public anyway.
    - `/`, `/static/*`, `/healthz`, `/api/login`, `/api/version`, `/sw.js`,
      `/share-target` exempt.
    - Otherwise accept token from `Authorization: Bearer …` header or
      `?token=…` query string.

    A plain ASGI middleware, not ``BaseHTTPMiddleware``: that base class
    re-streams every body in chunks, which hides each response's real size
    from the outer compression layer and defeats its minimum-size rule.
    """

    def __init__(self, app: ASGIApp, get_token: Callable[[], str]) -> None:
        self.app = app
        self._get_token = get_token

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        request = Request(scope)
        tokenless = self._admits_without_token(request)
        passed = tokenless or self._presents_token(request)
        exempt = self._is_exempt(request.url.path)
        if tokenless and not exempt and is_cross_origin_write(request):
            refused = JSONResponse(
                status_code=403, content={"detail": "cross-origin request refused"}
            )
            await refused(scope, receive, send)
            return
        if passed or exempt:
            if passed:
                request.state.auth_passed = True
            await self.app(scope, receive, send)
            return

        detail = (
            "missing or invalid bearer token"
            if self._token()
            else "no access token configured: set a password on the server's PC first"
        )
        response = JSONResponse(
            status_code=401,
            content={"detail": detail},
            headers={"WWW-Authenticate": 'Bearer realm="photo-ocr"'},
        )
        await response(scope, receive, send)

    @staticmethod
    def _is_exempt(path: str) -> bool:
        return path in _AUTH_EXEMPT_EXACT or any(
            path.startswith(p) for p in _AUTH_EXEMPT_PREFIXES
        )

    def _token(self) -> str:
        return (self._get_token() or "").strip()

    @staticmethod
    def _admits_without_token(request: Request) -> bool:
        """True when no credential is needed: only the PC itself, token or not."""
        # A loopback socket is also every tunnelled request; only one without
        # the tunnel's client header is the PC, whatever the proxy headers say.
        return is_pc_itself(request)

    def _presents_token(self, request: Request) -> bool:
        """True when the call carries the configured token, by header or query."""
        token = self._token()
        if not token:
            return False
        presented = ""
        auth_header = request.headers.get("authorization", "")
        if auth_header.lower().startswith("bearer "):
            presented = auth_header[7:].strip()
        if not presented:
            presented = request.query_params.get("token", "").strip()

        return bool(presented) and hmac.compare_digest(presented, token)
