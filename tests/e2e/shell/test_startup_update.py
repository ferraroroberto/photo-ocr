"""Browser check of the startup update prompt and the "Update automatically" row.

The server half is `src/self_restart.py` (vendored, tested in project-scaffolding and, for its
wiring, in `tests/api/webapp/test_restart_api.py`). The two routes are stubbed here so the test
never pulls, fetches or restarts anything: it covers what only a page can show, the prompt a
behind checkout raises at boot and the Settings row that keeps its switch on the server. The
newer-build banner is covered here too, with a stubbed build hash.
"""

from __future__ import annotations

import json

from playwright.sync_api import Page, Route, expect

from tests.e2e._surface import surface

_BEHIND = {
    "state": "behind", "behind": 2, "ahead": 0, "auto_update": False,
    "checked_at": "2026-12-02T08:00:00Z", "target": "app",
}


def test_startup_prompt_and_auto_update_row(authed_page: Page, base_url: str) -> None:
    page = authed_page
    store = {"enabled": False}
    posts: list[dict] = []

    def startup(route: Route) -> None:
        route.fulfill(status=200, content_type="application/json", body=json.dumps(_BEHIND))

    def auto_update(route: Route) -> None:
        if route.request.method == "POST":
            body = json.loads(route.request.post_data or "{}")
            posts.append(body)
            store["enabled"] = body["enabled"]
        route.fulfill(status=200, content_type="application/json", body=json.dumps(store))

    page.route("**/api/restart/startup-check", startup)
    page.route("**/api/restart/auto-update", auto_update)
    errors: list[str] = []
    page.on("pageerror", lambda exc: errors.append(str(exc)))
    page.goto(f"{base_url}/", wait_until="domcontentloaded")

    # Behind at startup: one prompt, offering the pull and restart, never a restart on its own.
    prompt = page.locator('[data-surface="app.startup-update"]')
    expect(prompt).to_be_visible()
    expect(prompt).to_contain_text("Update available")
    expect(prompt.get_by_role("button", name="Pull and restart")).to_be_visible()
    surface(page, "app.startup-update")

    # The row is off until the server says otherwise, and a tap saves it there.
    page.locator("#paneCapture .home-settings").click()
    group = page.locator('[data-surface="settings.updates"]')
    expect(group).to_be_visible()
    switch = group.get_by_role("switch", name="Update automatically")
    expect(switch).to_have_attribute("aria-checked", "false")
    surface(page, "settings.updates")
    switch.click()
    expect(switch).to_have_attribute("aria-checked", "true")
    assert posts == [{"enabled": True}], posts

    # A server on a newer build than the page offers a reload, read on return to the page.
    page.route(
        "**/api/version",
        lambda route: route.fulfill(
            status=200, content_type="application/json", body='{"asset_hash": "newer-build"}'
        ),
    )
    page.evaluate("document.dispatchEvent(new Event('visibilitychange'))")
    banner = page.locator('[data-surface="app.update-banner"]')
    expect(banner).to_contain_text("New version available")
    surface(page, "app.update-banner")
    assert not errors, errors
