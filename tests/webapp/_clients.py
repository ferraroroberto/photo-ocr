"""Where a TestClient's calls come from.

Starlette's TestClient calls from ``testclient``, which the auth gate counts as
another device. With no token configured another device is refused, so a test
of the app's own behaviour calls as the PC itself instead.
"""

from __future__ import annotations

PC_CLIENT = ("127.0.0.1", 50000)
