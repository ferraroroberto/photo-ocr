"""Which JavaScript the page runs: the ES-module bundle or the separate modules."""

from __future__ import annotations

from playwright.sync_api import Page

from app.webapp.routers.misc import UNBUNDLED_COOKIE


def serve_separate_modules(page: Page, base_url: str) -> None:
    """Load the next page on its own modules, not the bundle.

    A test that imports a live module by its URL (``/static/state.js``) must
    reach the instance the page runs, and the bundle holds that code under a
    different URL.
    """
    page.context.add_cookies([{"name": UNBUNDLED_COOKIE, "value": "1", "url": base_url}])
