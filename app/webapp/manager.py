"""Webapp process manager — adopt-or-spawn for the HTTP/2 webapp.

Mirrors voice-transcriber's webapp manager:

- ``status()`` checks ``GET /healthz`` and a low-level TCP probe.
- ``start()`` adopts an already-listening uvicorn (no second spawn) or
  spawns ``python -m app.webapp.serve`` from this venv.
- ``stop()`` only terminates a process this manager spawned. An
  externally started uvicorn is left alone.

Used by the tray so launching ``tray.bat`` brings up the webapp.
Standalone ``scripts/webapp.bat`` is the "server only, no tray" alternative.
"""

from __future__ import annotations

# Standard library imports
import logging
import os
import socket
import subprocess
import sys
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, List, Optional

# Third-party imports
import requests
from cryptography import x509

# Local imports
from app.tray.single_instance import cross_process_lock
from src.cloudflared_runner import stop_process
from src.no_window import NEW_GROUP_NO_WINDOW, NO_WINDOW

logger = logging.getLogger(__name__)

OWNERSHIP_NONE = "none"
OWNERSHIP_OURS = "ours"
OWNERSHIP_EXTERNAL = "external"

PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent

# iOS/macOS reject a TLS leaf whose validity span exceeds this; the Tailscale
# (Let's Encrypt) leaf is ~90 days, well inside it.
APPLE_MAX_VALIDITY_DAYS = 398
# The default bind, so a phone reaches the PWA over LAN or Tailscale. Non-loopback
# calls need the bearer token once ``auth_token`` is set (opt-in, see the README);
# ``webapp.host`` in config/config.json narrows the bind.
# security-exempt: deliberate all-interfaces bind for phone access, gated by the bearer-token middleware when auth_token is set
BIND_ALL = "0.0.0.0"
_over_cap_warned: set[tuple[str, int]] = set()


@dataclass(frozen=True)
class WebappManagerConfig:
    """Runtime knobs read from config/config.json's `webapp` section."""

    enabled: bool = True
    host: str = BIND_ALL
    port: int = 8444
    startup_timeout_seconds: float = 15.0
    request_timeout_seconds: float = 1.0
    poll_interval_seconds: float = 0.4
    # hypercorn serves HTTP/2 over the certificate; uvicorn is the HTTP/1.1 fallback.
    server: str = "hypercorn"


@dataclass
class WebappStatus:
    running: bool
    ownership: str
    pid: Optional[int]
    port: int
    base_url: str  # https://… when cert exists, http://… otherwise
    detail: str


def load_config(raw: Optional[Dict[str, Any]] = None) -> WebappManagerConfig:
    raw = raw or {}
    return WebappManagerConfig(
        enabled=bool(raw.get("enabled", True)),
        host=str(raw.get("host", BIND_ALL)),
        port=int(raw.get("port", 8444)),
        server=str(raw.get("server", "hypercorn")),
    )


def leaf_validity_days(cert_file: Path) -> Optional[int]:
    """Whole days between the leaf's notBefore and notAfter, or None if unreadable."""
    try:
        cert = x509.load_pem_x509_certificate(cert_file.read_bytes())
        return (cert.not_valid_after_utc - cert.not_valid_before_utc).days
    except (OSError, ValueError) as exc:
        logger.warning(f"⚠️  Could not read the validity span of {cert_file.name}: {exc}")
        return None


def _warn_over_cap_once(cert: Path, days: int) -> None:
    # cert_paths() runs on every status poll; one warning per cert file version.
    marker = (str(cert), cert.stat().st_mtime_ns)
    if marker in _over_cap_warned:
        return
    _over_cap_warned.add(marker)
    logger.warning(
        f"⚠️  {cert} is valid for {days} days, over Apple's "
        f"{APPLE_MAX_VALIDITY_DAYS}-day cap — refusing it (iOS would reject it); "
        "reissue with scripts/gen_tailscale_cert.py"
    )


def cert_paths(project_root: Optional[Path] = None) -> Optional[tuple[Path, Path]]:
    """Return the cert/key pair to serve, or None when absent or unusable.

    A leaf valid for more than Apple's 398-day cap is refused: iOS rejects it,
    so serving it would make the PWA unreachable from an iPhone. The caller
    falls back to plain HTTP, which is loud, rather than a silent TLS failure.
    """
    root = project_root or PROJECT_ROOT
    cert = root / "webapp" / "certificates" / "cert.pem"
    key = root / "webapp" / "certificates" / "key.pem"
    if not (cert.exists() and key.exists()):
        return None
    days = leaf_validity_days(cert)
    if days is not None and days > APPLE_MAX_VALIDITY_DAYS:
        _warn_over_cap_once(cert, days)
        return None
    return cert, key


def _renew_tailscale_cert() -> None:
    """Best-effort auto-renew of the Tailscale (Let's Encrypt) cert before spawn.

    Mirrors the ``scripts/webapp.bat`` ``--check`` hook so the tray-owned boot path also
    self-heals a cert expiring within 30 days. No-op when the cert is missing or
    is not a ``.ts.net`` cert; never raises, so a renewal hiccup can't block the
    webapp from starting — a failed renewal is logged instead, so it is
    diagnosable from logs rather than silent until the cert expires.
    """
    script = PROJECT_ROOT / "scripts" / "gen_tailscale_cert.py"
    if not script.exists():
        return
    try:
        result = subprocess.run(
            [sys.executable, str(script), "--check"],
            cwd=str(PROJECT_ROOT),
            capture_output=True,
            text=True,
            timeout=60,
            creationflags=NO_WINDOW,
        )
        output = (result.stdout or result.stderr or "").strip()
        if result.returncode != 0:
            logger.warning(
                f"⚠️  Tailscale cert renew check exited {result.returncode}: {output}"
            )
        elif "[WARN]" in output:
            logger.warning(f"⚠️  Tailscale cert renew check: {output}")
    except (OSError, subprocess.SubprocessError) as exc:
        logger.warning(f"⚠️  Tailscale cert renew check failed: {exc}")


def dial_host(host: str) -> str:
    """The address this machine dials for a server bound to ``host``."""
    return "127.0.0.1" if host == BIND_ALL else host


def _probe_url(scheme: str, host: str, port: int) -> str:
    return f"{scheme}://{dial_host(host)}:{port}"


class WebappManager:
    """Start / stop / health-check the webapp uvicorn process."""

    def __init__(self, config: Optional[WebappManagerConfig] = None) -> None:
        self.config = config or WebappManagerConfig()
        self._proc: Optional[subprocess.Popen] = None
        self._session = requests.Session()
        # Loopback probe against a cert issued for the .ts.net name (or a
        # legacy self-signed one) — hostname never matches 127.0.0.1.
        # probe-fake-exempt: comment-only change, the probe itself is untouched
        # security-exempt: this app's own server on 127.0.0.1, whose certificate names the tailnet host
        self._session.verify = False
        try:
            import urllib3
            from urllib3.exceptions import InsecureRequestWarning
            urllib3.disable_warnings(InsecureRequestWarning)
        except Exception:
            pass

    @property
    def spawned_pid(self) -> Optional[int]:
        """Pid of the child this manager spawned, or None when none is alive.

        Available the moment ``start(wait=False)`` returns, before the port binds
        (``status().pid`` is None until then); None for an adopted external webapp."""
        proc = self._proc
        return proc.pid if proc is not None and proc.poll() is None else None

    @property
    def base_url(self) -> str:
        scheme = "https" if cert_paths() else "http"
        return _probe_url(scheme, self.config.host, self.config.port)

    def is_reachable(self) -> bool:
        for scheme in ("https", "http"):
            url = _probe_url(scheme, self.config.host, self.config.port) + "/healthz"
            try:
                # security-exempt: probes this webapp's own host and port from its manager config; no request or page supplies the URL
                r = self._session.get(url, timeout=self.config.request_timeout_seconds)
                if r.status_code == 200:
                    return True
            except requests.RequestException:
                continue
        return False

    def is_port_in_use(self) -> bool:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            s.settimeout(0.2)
            return s.connect_ex((dial_host(self.config.host), self.config.port)) == 0

    def status(self) -> WebappStatus:
        running_here = self._proc is not None and self._proc.poll() is None
        reachable = self.is_reachable() or self.is_port_in_use()

        if running_here and reachable:
            return WebappStatus(
                running=True,
                ownership=OWNERSHIP_OURS,
                pid=self._proc.pid,
                port=self.config.port,
                base_url=self.base_url,
                detail="running (started by this process)",
            )
        if reachable:
            return WebappStatus(
                running=True,
                ownership=OWNERSHIP_EXTERNAL,
                pid=None,
                port=self.config.port,
                base_url=self.base_url,
                detail="running (external — adopted)",
            )
        return WebappStatus(
            running=False,
            ownership=OWNERSHIP_NONE,
            pid=None,
            port=self.config.port,
            base_url=self.base_url,
            detail="not running",
        )

    def start(self, wait: bool = True) -> WebappStatus:
        if not self.config.enabled:
            logger.info("ℹ️  Webapp is disabled in config (webapp.enabled=false)")
            return self.status()

        # Race-safe adopt-or-spawn: serialize the
        # status()-then-Popen critical section across processes so two trays
        # starting at once cannot both spawn uvicorn. The loser blocks, then
        # re-checks below and adopts the now-listening webapp. The lock is held
        # through _wait_until_ready so a serialized caller sees a bound port.
        # cross_process_lock fails open (Windows mutex glitch / non-Windows), so
        # it never blocks startup. Vendored byte-identical from the scaffold.
        # term-app-exempt: this app's fixed identifier; probe-fake-exempt: only this comment added
        with cross_process_lock(rf"Global\photo-ocr-webapp-start-{self.config.port}"):
            current = self.status()
            if current.running and current.ownership == OWNERSHIP_OURS:
                logger.info(f"ℹ️  Webapp already {current.detail}")
                return current
            if current.running:
                logger.info(f"🔗 Adopting external webapp at {current.base_url}")
                return current

            _renew_tailscale_cert()
            cmd = self._build_command()
            logger.info(f"🚀 Starting webapp: {' '.join(cmd)}")

            env = os.environ.copy()
            env["PYTHONIOENCODING"] = "utf-8"
            env["PYTHONUTF8"] = "1"

            try:
                popen_kwargs: Dict[str, Any] = dict(
                    cwd=str(PROJECT_ROOT),
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    env=env,
                    creationflags=NEW_GROUP_NO_WINDOW,
                )
                self._proc = subprocess.Popen(cmd, **popen_kwargs)
            except FileNotFoundError as exc:
                raise RuntimeError(f"❌ python launcher not found: {exc}") from exc
            except Exception as exc:
                raise RuntimeError(f"❌ failed to launch webapp: {exc}") from exc

            if wait:
                self._wait_until_ready()
            return self.status()

    def restart(self, wait: bool = True) -> WebappStatus:
        """Stop (if we own it) and start again. Used by the tray to pick up code changes."""
        status = self.status()
        if status.running and status.ownership == OWNERSHIP_EXTERNAL:
            raise RuntimeError(
                "Webapp is running but was started externally — cannot restart from here"
            )
        if status.running:
            self.stop()
        return self.start(wait=wait)

    def stop(self) -> WebappStatus:
        status = self.status()
        if status.ownership == OWNERSHIP_EXTERNAL:
            logger.info("✋ Leaving external webapp running (not ours)")
            return status
        if not status.running or self._proc is None:
            return status

        p = self._proc
        try:
            stop_process(p, "webapp")
        finally:
            self._proc = None

        return WebappStatus(
            running=False,
            ownership=OWNERSHIP_NONE,
            pid=None,
            port=self.config.port,
            base_url=self.base_url,
            detail="stopped",
        )

    def _build_command(
        self,
        *,
        host: Optional[str] = None,
        port: Optional[int] = None,
        python: Optional[str] = None,
    ) -> List[str]:
        """Build the ``app.webapp.serve`` argv for this webapp.

        ``host``/``port``/``python`` default to ``self.config`` and
        ``sys.executable`` — override them for a caller that needs a
        different bind or interpreter (``scripts/run_named_tunnel.py``'s
        headless/no-tray boot) without re-deriving the rest of the argv or
        the cert lookup.
        """
        cmd: List[str] = [
            python if python is not None else sys.executable,
            "-m",
            "app.webapp.serve",
            "--host",
            host if host is not None else self.config.host,
            "--port",
            str(port if port is not None else self.config.port),
            "--log-level",
            "warning",
            "--server",
            self.config.server,
        ]
        certs = cert_paths()
        if certs is not None:
            cert, key = certs
            cmd.extend([
                "--ssl-keyfile",
                str(key),
                "--ssl-certfile",
                str(cert),
            ])
        return cmd

    def _wait_until_ready(self) -> None:
        deadline = time.time() + self.config.startup_timeout_seconds
        while time.time() < deadline:
            if self._proc is None or self._proc.poll() is not None:
                raise RuntimeError("❌ webapp uvicorn exited before becoming ready")
            if self.is_reachable():
                logger.info(f"✅ Webapp ready at {self.base_url}")
                return
            time.sleep(self.config.poll_interval_seconds)
        raise RuntimeError(
            f"❌ webapp did not become ready within "
            f"{self.config.startup_timeout_seconds}s"
        )
