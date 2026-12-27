"""The disposable start smoke the clean-tree ratchet runs (``[clean_tree_ratchet]``).

Boots the webapp on a free loopback port with a scratch data directory, waits for
``/healthz`` and stops it (``scripts/disposable_webapp.py``), never the live tray.
The boot is kept off the network: git may use no transport, so the start-up update
check reads ``unknown`` instead of fetching, and npm only reads its cache.
"""

from __future__ import annotations

import logging
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from scripts.disposable_webapp import WebappBootError, disposable_webapp  # noqa: E402

logger = logging.getLogger("start_smoke")
STARTUP_TIMEOUT_S = 45.0
# Read by git and npx in the webapp this process spawns.
OFFLINE_ENV = {"GIT_ALLOW_PROTOCOL": "file", "npm_config_offline": "true"}


def main() -> int:
    logging.basicConfig(level=logging.INFO, format="%(message)s", stream=sys.stderr)
    os.environ.update(OFFLINE_ENV)
    try:
        with disposable_webapp(startup_timeout=STARTUP_TIMEOUT_S):
            pass
    except WebappBootError as exc:
        logger.error("❌ start smoke: %s", exc)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
