"""The cert script's closing message never points at plain http.

With a certificate in place the webapp serves HTTPS only on 8444, so an
``http://`` hint fails at the TLS layer.
"""

from __future__ import annotations

from scripts.gen_tailscale_cert import _next_steps_message


def test_message_points_at_https_only() -> None:
    text = _next_steps_message("box.tail1234.ts.net")

    assert "https://box.tail1234.ts.net:8444" in text
    assert "https://localhost:8444" in text
    assert "hostname-mismatch" in text
    assert "http://" not in text.replace("https://", "")
