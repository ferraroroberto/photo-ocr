"""Settings > Security, walked inside the Settings test: the Password row and the
vendored Set password sheet inside the app's own styles. The sheet's behaviour
is proven in project-scaffolding; this proves the app's wiring of the row, the
post and the restart. ``/api/security/password`` is mocked, so nothing is
stored; the real route is covered by ``tests/api/webapp/test_security_password.py``."""

from __future__ import annotations

import json

from playwright.sync_api import Page, Route, expect

from tests.e2e._surface import surface

# Throwaway text typed into the fields; the route that would store it is mocked.
_TYPED = "invented-2468"


def mock_security(page: Page) -> None:
    """A store with no password yet. The first save applies at once; a later
    one reports a needed restart, which this app's server never does, so the
    wiring of Restart now can be seen."""
    posts: list[dict] = []

    def handle(route: Route) -> None:
        if route.request.method == "POST":
            posts.append(json.loads(route.request.post_data or "{}"))
            body = {"restart_needed": len(posts) > 1, "access_token_created": False}
        else:
            body = {"configured": bool(posts)}
        route.fulfill(status=200, content_type="application/json", body=json.dumps(body))

    page.route("**/api/security/password", handle)


def walk_security(page: Page) -> None:
    """From the open Settings pane; leaves it with the sheets closed."""
    row = page.locator("#securityPasswordRow")
    value = row.locator("[data-security-password-state]")
    expect(value).to_have_text("Not set")
    expect(value).to_have_attribute("data-tone", "attention")
    surface(page, "shared.security")

    sheet = page.locator("dialog.security-password")
    new = sheet.locator(".security-password-new")
    confirm = sheet.locator(".security-password-confirm")
    save = sheet.locator(".security-password-save")
    row.click()
    expect(save).to_be_disabled()
    new.fill(_TYPED)
    confirm.fill(_TYPED + "0")
    save.click()
    expect(sheet.locator(".security-password-error")).to_have_text("The two passwords differ")
    surface(page, "shared.set-password")

    confirm.fill(_TYPED)
    save.click()
    expect(sheet.locator(".security-password-title")).to_have_text("Password saved")
    expect(sheet.locator(".security-password-restart")).to_be_hidden()
    sheet.locator(".security-password-done").click()
    expect(value).to_have_text("Set")

    # A reported restart is offered, and hands over to the app's restart sheet.
    row.click()
    new.fill(_TYPED)
    confirm.fill(_TYPED)
    save.click()
    sheet.locator(".security-password-restart").click()
    restart = page.locator("dialog.restart-sheet")
    expect(restart).to_be_visible()
    page.keyboard.press("Escape")
    expect(restart).to_be_hidden()
