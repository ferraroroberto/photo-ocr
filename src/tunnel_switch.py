"""Whether this app's Cloudflare tunnel is switched on.

The tunnel is off unless ``webapp/tunnel_switch.json`` says otherwise::

    {"on": true, "until": "2026-12-17T22:00:00+00:00"}

App Launcher's Settings > Security writes the file; this app only reads it.
The tray checks it every :data:`RECONCILE_SECONDS` and starts or stops its
cloudflared child to match, so a switch lands without a restart and a tray
boot with nothing switched on opens no public endpoint.

A missing or unreadable file, ``on`` not exactly ``true``, or an ``until``
that has passed or cannot be read all mean off: a doubt about the switch
keeps the tunnel closed. ``until`` is honoured here as well as by the
launcher, so a tunnel closes on time even while the launcher is down. An
``until`` without a UTC offset is unreadable, since its moment is unknown.
"""

from __future__ import annotations

import json
import logging
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

logger = logging.getLogger(__name__)

PROJECT_ROOT = Path(__file__).resolve().parent.parent
SWITCH_FILE = PROJECT_ROOT / "webapp" / "tunnel_switch.json"
LOG_FILE = PROJECT_ROOT / "webapp" / "cloudflared.log"
# Short enough that a switch from the phone feels immediate, long enough that
# the tray's idle cost is one small file read.
RECONCILE_SECONDS = 5.0
# A failed start (no binary, launch error) waits this long before the next try,
# so a broken install does not toast every few seconds.
RETRY_AFTER_FAILURE_SECONDS = 60.0


def tunnel_wanted(path: Path = SWITCH_FILE, now: Optional[datetime] = None) -> bool:
    """Return whether the switch file asks for the tunnel to be up right now."""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return False
    except (OSError, ValueError) as exc:
        logger.warning(f"⚠️  tunnel switch unreadable, treated as off: {exc}")
        return False
    if not isinstance(data, dict) or data.get("on") is not True:
        return False
    until = data.get("until")
    if until is None:
        return True
    try:
        end = datetime.fromisoformat(str(until))
    except ValueError:
        logger.warning("⚠️  tunnel switch 'until' unreadable, treated as off")
        return False
    if end.tzinfo is None:
        logger.warning("⚠️  tunnel switch 'until' has no UTC offset, treated as off")
        return False
    return (now or datetime.now(timezone.utc)) < end
