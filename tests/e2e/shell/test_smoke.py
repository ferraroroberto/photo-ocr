"""Smoke tests for the webapp.

Tight by design: two tests that catch the bugs we actually hit on the
SPA — one boot test (JS exceptions on boot, empty select dropdowns,
Capture zone, sign-in sheet not opening) and one Settings test (the header
gear, prompt preview, dirty-aware Save). Expand iteratively if
regressions slip through — do NOT turn this file into a regression net
for every feature.
"""

from __future__ import annotations

import json
import re

import pytest
from playwright.sync_api import Page, expect

from tests.e2e._data_structure import mock_schema, walk_data_structure
from tests.e2e._modules import serve_separate_modules
from tests.e2e._security import mock_security, walk_security
from tests.e2e._surface import surface
from tests.e2e.conftest import is_unpainted

pytestmark = pytest.mark.smoke


def _navigate_collecting_errors(
    page: Page, base_url: str, *, boot_settled: bool = False
) -> list[str]:
    """Open the SPA and capture any uncaught JS errors during boot.

    ``boot_settled`` also waits for boot's last network step (the History
    request), so the response's render is the only thing left to run.
    """
    errors: list[str] = []
    page.on("pageerror", lambda exc: errors.append(str(exc)))
    if boot_settled:
        with page.expect_response(lambda r: "/api/sessions?" in r.url):
            page.goto(f"{base_url}/", wait_until="domcontentloaded")
    else:
        page.goto(f"{base_url}/", wait_until="domcontentloaded")
    # #extractBtn is rendered server-side in index.html; waiting for it
    # confirms the static document parsed without an early script crash.
    page.wait_for_selector("#extractBtn", state="attached", timeout=5_000)
    return errors


def test_boot_renders_spa(authed_page: Page, base_url: str) -> None:
    """One page load, four boot checks (they shared an identical setup and
    each paid a load per projection): no JS errors, the Settings rows filled
    from the config, the Capture zone rendered, and a 401 opening the vendored
    sign-in sheet. The sheet check reloads the page, so it runs last."""
    errors = _navigate_collecting_errors(authed_page, base_url, boot_settled=True)
    # boot() awaits fetchConfig, then the History request, then renders.
    # Two animation frames after that response let the continuation that
    # consumes it run, so anything thrown during boot has fanned out as
    # pageerror — no fixed timer.
    authed_page.evaluate(
        "() => new Promise(r => requestAnimationFrame(() => requestAnimationFrame(r)))"
    )
    assert errors == [], "JS errors during boot:\n  - " + "\n  - ".join(errors)

    # renderSettings runs after /api/config resolves: the default model and
    # style rows must carry a value, or the config never reached the page.
    for row in ("#setModelValue", "#setStyleValue", "#setRetentionValue"):
        expect(authed_page.locator(row)).not_to_have_text("")

    # The empty take shows only its two starts (Choose photos the primary,
    # Camera the second): no Extract, no switch row, no status line, and a
    # header with no exception (#194).
    empty = authed_page.locator("#takeEmpty")
    expect(empty).to_be_visible()
    expect(empty.locator(".choose-photos-btn")).to_have_class(re.compile(r"\bbutton-primary\b"))
    expect(empty.locator(".camera-btn")).to_be_visible()
    expect(authed_page.locator("#takeBuild")).to_be_hidden()
    expect(authed_page.locator("#extractBtn")).to_be_hidden()
    expect(authed_page.get_by_role("switch", name="Save to history")).to_be_hidden()
    expect(authed_page.locator("#takeResult")).to_be_hidden()
    expect(authed_page.locator("#captureHeadline")).to_have_text("")
    surface(authed_page, "capture.empty")

    # The bearer middleware bypasses loopback, so a bad token from 127.0.0.1
    # never surfaces the sheet on its own; a stubbed 401 on /api/config is
    # the same signal the app reacts to.
    authed_page.route(
        "**/api/config",
        lambda route: route.fulfill(status=401, json={"detail": "auth required"}),
    )
    authed_page.reload(wait_until="domcontentloaded")
    sheet = authed_page.locator("dialog.sign-in")
    expect(sheet).to_be_visible()
    pw = sheet.locator("input[type=password]")
    expect(pw).to_be_editable()
    pw.fill("dummy")
    expect(pw).to_have_value("dummy")
    expect(sheet.locator("[data-track=sign-in-submit]")).to_be_enabled()
    surface(authed_page, "shared.login")


class _ConfigStore:
    """``/api/config`` served from memory: GET reads it, POST patches it, and
    one POST can be made to fail. The checkout's real config is never written."""

    def __init__(self) -> None:
        self.store: dict = {}
        self.posts: list[dict] = []
        self.fail_next = False

    def handle(self, route) -> None:
        if route.request.method == "POST":
            patch = json.loads(route.request.post_data or "{}")
            self.posts.append(patch)
            if self.fail_next:
                self.fail_next = False
                route.fulfill(status=500, content_type="application/json",
                              body=json.dumps({"detail": "invented failure"}))
                return
            self.store.update(patch)
            route.fulfill(status=200, content_type="application/json",
                          body=json.dumps({"ok": True, "config": dict(self.store)}))
            return
        if not self.store:
            body = route.fetch().json()
            body["ocr_models_available"] = ["gemini_flash", "claude_opus"]
            body["ocr_model_default"] = "gemini_flash"
            body["history_retention_days"] = 45  # outside the presets
            body["max_photos_per_session"] = 50
            self.store.update(body)
        route.fulfill(status=200, content_type="application/json", body=json.dumps(self.store))


def _open_settings_from_the_gear(page: Page):
    # The Capture pane is the default tab; Settings starts closed. The nav
    # lists only the real destinations, and every pane opens with the
    # home-head row: theme toggle, then the gear.
    pane = page.locator("#paneSettings")
    expect(pane).to_be_hidden()
    expect(page.locator('.tabs .tab[data-tab="settings"]')).to_have_count(0)
    expect(page.locator(".tabs .tab")).to_have_count(2)
    for tab_pane in ("#paneCapture", "#paneHistory"):
        head = page.locator(f"{tab_pane} > .card.home-head")
        expect(head.locator(".theme-toggle")).to_have_count(1)
        expect(head.locator(".home-settings")).to_have_count(1)
        # .icon-button's (project-scaffolding#339): a glyph on nothing at rest
        assert is_unpainted(head.locator(".home-toggle"))
    page.locator("#paneCapture .home-settings").click()
    expect(pane).to_be_visible()
    # The page is a modal dialog over the tab, which stays as it was.
    assert pane.evaluate("el => el.matches('dialog:modal')")
    expect(pane.locator(".settings-page-title")).to_have_text("Settings")
    return pane


def _close_and_escape_return_to_the_tab(page: Page, pane) -> None:
    close = pane.get_by_role("button", name="Close settings")
    close.click()
    expect(pane).to_be_hidden()
    expect(page.locator("#paneCapture")).to_be_visible()
    # The toast rode inside the page while it was open, and is back outside.
    expect(page.locator("main.app > #toast")).to_have_count(1)
    page.locator("#tabHistory").click()
    page.locator("#paneHistory .home-settings").click()
    expect(pane).to_be_visible()
    expect(pane.locator(":scope > #toast")).to_have_count(1)
    page.keyboard.press("Escape")
    expect(pane).to_be_hidden()
    expect(page.locator("#paneHistory")).to_be_visible()
    page.locator("#paneHistory .home-settings").click()
    expect(pane).to_be_visible()


def _pick_default_model_and_style(page: Page, config: _ConfigStore) -> None:
    # Default model: a picker sheet; the pick saves at once, with a toast,
    # and survives a reload (the store is what GET /api/config serves).
    page.locator("#setModel").click()
    surface(page, "settings.model-sheet")
    page.locator("dialog.sheet").get_by_role("button", name="Claude Opus").click()
    expect(page.locator("#setModelValue")).to_have_text("Claude Opus")
    expect(page.locator("#toast")).to_contain_text("Default model: Claude Opus")
    assert config.posts[-1] == {"ocr_model_default": "claude_opus"}, config.posts
    # A failed save says so and keeps the row's old value.
    config.fail_next = True
    page.locator("#setModel").click()
    page.locator("dialog.sheet").get_by_role("button", name="Gemini Flash").click()
    expect(page.locator("#toast")).to_contain_text("Save failed")
    expect(page.locator("#setModelValue")).to_have_text("Claude Opus")

    # Style: the same picker for the default style.
    page.locator("#setStyle").click()
    surface(page, "settings.style-sheet")
    page.keyboard.press("Escape")
    expect(page.locator("dialog.sheet")).to_have_count(0)


def _pick_retention_preset(page: Page, posts: list[dict]) -> None:
    # Keep takes for: 45 days is not a preset, so it shows as-is and no
    # segment is raised until one is picked.
    expect(page.locator("#setRetentionValue")).to_have_text("45 days")
    page.locator("#setRetention").click()
    sheet = page.locator("dialog.sheet")
    expect(sheet).to_contain_text("Now 45 days")
    expect(sheet.locator(".segmented-item[aria-pressed='true']")).to_have_count(0)
    surface(page, "settings.retention-sheet")
    sheet.get_by_role("button", name="90 days").click()
    expect(sheet.locator(".segmented-item[aria-pressed='true']")).to_have_text("90 days")
    expect(page.locator("#setRetentionValue")).to_have_text("90 days")
    assert posts[-1] == {"history_retention_days": 90}, posts
    page.keyboard.press("Escape")
    expect(sheet).to_have_count(0)


def _set_max_photos(page: Page, posts: list[dict]) -> None:
    # Max photos: saves when the field is left, inside 1-100 only. A refused
    # number stays in the field, unsaved, with the reason under the row.
    field = page.locator("#maxPhotosInput")
    sent = len(posts)
    field.fill("500")
    field.press("Enter")
    expect(page.locator("#maxPhotosError")).to_be_visible()
    surface(page, "settings.max-photos-error")
    expect(field).to_have_value("500")
    assert len(posts) == sent, posts
    with page.expect_response("**/api/config"):
        field.fill("20")
        field.press("Enter")
    expect(page.locator("#maxPhotosError")).to_be_hidden()
    assert posts[-1] == {"max_photos_per_session": 20}, posts


def _assert_type_scale(page: Page) -> None:
    # Type scale (TYPE-01): row values sit on body-sm (14px), row labels on
    # body (16px), never the 12px caption; every control inherits the page
    # font (the vendored base layer).
    sizes = page.evaluate(
        "['#setModelValue', '#setModel .settings-row-label']"
        ".map(q => getComputedStyle(document.querySelector(q)).fontSize)"
    )
    assert sizes == ["14px", "16px"], sizes
    off = page.evaluate(
        """() => {
          const body = getComputedStyle(document.body).fontFamily;
          return [...document.querySelectorAll('button, input, select, textarea')]
            .filter(e => getComputedStyle(e).fontFamily !== body).length;
        }"""
    )
    assert off == 0, off


def _text_size_large_survives_reload(page: Page) -> None:
    # Text size (A11Y-02): the zoom lock's escape, the vendored segmented
    # control. Large scales the root font-size and survives a reload.
    expect(page.get_by_role("group", name="Text size")).to_be_visible()
    page.locator('#textSizeControl [data-textsize="large"]').click()
    expect(page.locator('#textSizeControl [data-textsize="large"]')).to_have_attribute(
        "aria-pressed", "true"
    )
    expect(page.locator("html")).to_have_attribute("data-textsize", "large")
    root_px = page.evaluate("getComputedStyle(document.documentElement).fontSize")
    assert root_px == "18px", f"Large should be 112.5% of 16px, got {root_px}"
    page.reload(wait_until="domcontentloaded")
    expect(page.locator("html")).to_have_attribute("data-textsize", "large")


def _expect_delete_all_is_the_outlined_danger_button(pane) -> None:
    """Delete all is the vendored `.button-tint.danger`, last in Storage, opening a dialog."""
    delete_all = pane.locator(".settings-group").last.locator(".settings-action").last.locator("button")
    expect(delete_all).to_have_id("cleanAll")
    expect(delete_all).to_have_class(re.compile(r"\bbutton-tint\b"))
    expect(delete_all).to_have_class(re.compile(r"\bdanger\b"))
    expect(delete_all).to_have_attribute("aria-haspopup", "dialog")


_BEHIND = {
    "state": "behind", "behind": 2, "ahead": 0, "auto_update": False,
    "checked_at": "2026-12-02T08:00:00Z", "target": "app",
}


def _stub_restart_routes(page: Page) -> list[dict]:
    """A checkout behind its remote and an auto-update switch held in memory,
    so the test never pulls, fetches or restarts anything (the server half is
    ``tests/api/webapp/test_restart_api.py``). Returns the switch's POSTs."""
    store = {"enabled": False}
    posts: list[dict] = []

    def auto_update(route) -> None:
        if route.request.method == "POST":
            body = json.loads(route.request.post_data or "{}")
            posts.append(body)
            store["enabled"] = body["enabled"]
        route.fulfill(status=200, content_type="application/json", body=json.dumps(store))

    page.route("**/api/restart/startup-check", lambda route: route.fulfill(json=_BEHIND))
    page.route("**/api/restart/auto-update", auto_update)
    return posts


def _dismiss_startup_prompt(page: Page) -> None:
    # Behind at startup: one prompt, offering the pull and restart, never a
    # restart on its own. Dismissed, so it is out of the way of the rest.
    prompt = page.locator('[data-surface="app.startup-update"]')
    expect(prompt).to_be_visible()
    expect(prompt).to_contain_text("Update available")
    expect(prompt.get_by_role("button", name="Pull and restart")).to_be_visible()
    surface(page, "app.startup-update")
    prompt.get_by_role("button", name="Dismiss").click()
    expect(prompt).to_be_hidden()


def _save_auto_update_on_the_server(page: Page, posts: list[dict]) -> None:
    # "Update automatically" is off until the server says otherwise, and a tap
    # saves it there.
    group = page.locator('[data-surface="settings.updates"]')
    expect(group).to_be_visible()
    switch = group.get_by_role("switch", name="Update automatically")
    expect(switch).to_have_attribute("aria-checked", "false")
    surface(page, "settings.updates")
    switch.click()
    expect(switch).to_have_attribute("aria-checked", "true")
    assert posts == [{"enabled": True}], posts


def _expect_newer_build_banner(page: Page) -> None:
    # A server on a newer build than the page offers a reload, read on return
    # to the page.
    page.route("**/api/version", lambda route: route.fulfill(json={"asset_hash": "newer-build"}))
    page.evaluate("document.dispatchEvent(new Event('visibilitychange'))")
    banner = page.locator('[data-surface="app.update-banner"]')
    expect(banner).to_contain_text("New version available")
    surface(page, "app.update-banner")


def test_settings_groups_save_as_they_change(
    authed_page: Page, base_url: str
) -> None:
    """Settings is never a tab (fleet NAV-03): it opens from the header gear
    every pane carries beside the theme toggle, as a full page that its close
    button and Escape leave.
    Its Display, Reading and Storage rows save to the server as they change,
    with a toast, and revert on a failed save; Data structure opens the
    vendored viewer, whose Copy Mermaid works over plain http; Security opens
    the vendored Set password sheet;
    the prompt opens read-only in a sheet; a retention outside the presets
    is shown as-is; the device keeps no model / style of its own (#197).
    The same load raises the startup update prompt, saves the "Update
    automatically" switch and ends on the newer-build banner.

    ``/api/config`` is served from an in-memory store here, so the test
    never writes the checkout's real config file."""
    config = _ConfigStore()
    posts = config.posts

    authed_page.route("**/api/config", config.handle)
    mock_schema(authed_page)
    mock_security(authed_page)
    update_posts = _stub_restart_routes(authed_page)
    # A device value left by the old Settings must not shadow the server.
    authed_page.add_init_script(
        # term-app-exempt: this app's fixed identifier
        "localStorage.setItem('photo-ocr.model', 'claude_opus');"
        "localStorage.setItem('photo-ocr.promptId', 'stale');"  # term-app-exempt: this app's fixed identifier
    )
    errors = _navigate_collecting_errors(authed_page, base_url)
    _dismiss_startup_prompt(authed_page)
    expect(authed_page.locator("#setModelValue")).to_have_text("Gemini Flash")
    assert authed_page.evaluate(
        # term-app-exempt: this app's fixed identifier
        "[localStorage.getItem('photo-ocr.model'), localStorage.getItem('photo-ocr.promptId')]"
    ) == [None, None]

    pane = _open_settings_from_the_gear(authed_page)

    # Sentence-case group labels (Updates shows once the server answers its setting); no card titles, no Save button.
    expect(pane.locator(".settings-group-label")).to_have_text(["Display", "Reading", "Data structure", "Updates", "Security", "Storage"])
    surface(authed_page, "settings.pane")
    expect(pane.locator(".card-title, #saveSettings, #ocrPromptPreview")).to_have_count(0)
    _expect_delete_all_is_the_outlined_danger_button(pane)
    walk_data_structure(authed_page)
    walk_security(authed_page)
    _save_auto_update_on_the_server(authed_page, update_posts)

    _pick_default_model_and_style(authed_page, config)

    _pick_retention_preset(authed_page, posts)

    _set_max_photos(authed_page, posts)

    # The prompt opens read-only in a sheet.
    authed_page.locator("#setPrompt").click()
    prompt = authed_page.locator("dialog.prompt-sheet-dialog .prompt-sheet-text")
    expect(prompt).to_be_visible()
    expect(prompt).not_to_have_text("")
    surface(authed_page, "settings.prompt-sheet")
    authed_page.keyboard.press("Escape")

    # Reload: everything came back from the server, nothing from the device;
    # Capture's chip starts from the new default.
    authed_page.reload(wait_until="domcontentloaded")
    expect(authed_page.locator("#setModelValue")).to_have_text("Claude Opus")
    expect(authed_page.locator("#setRetentionValue")).to_have_text("90 days")
    expect(authed_page.locator("#maxPhotosInput")).to_have_value("20")
    # term-app-exempt: this app's fixed identifier
    assert authed_page.evaluate("localStorage.getItem('photo-ocr.model')") is None
    expect(authed_page.locator("#takeModel")).to_have_attribute(
        "aria-label", "Model for this take: Claude Opus"
    )

    # The reload closed the page; reopen it, then leave by both ways out.
    authed_page.locator("#paneCapture .home-settings").click()
    _close_and_escape_return_to_the_tab(authed_page, pane)

    _assert_type_scale(authed_page)

    _text_size_large_survives_reload(authed_page)

    _expect_newer_build_banner(authed_page)
    assert not errors, errors


def test_save_to_history_switch_sets_incognito(
    authed_page: Page, base_url: str
) -> None:
    """The take's labelled "Save to history" switch is on by default and its
    inverse is the session's ``incognito`` flag. The switch appears with the
    first photo, after that photo's upload created the session, so a flip is
    written to the live take (``PATCH``), and the header names the off state."""
    import io
    import json
    import os

    pil = pytest.importorskip("PIL.Image", reason="Pillow needed to pick a photo")
    buf = io.BytesIO()
    # Noise, so the quality gate has nothing to say and the header's only
    # exception is the switch's.
    pil.frombytes("RGB", (128, 128), os.urandom(128 * 128 * 3)).save(buf, format="JPEG")

    created: list[dict] = []
    patched: list[dict] = []

    def create_session(route) -> None:
        created.append(json.loads(route.request.post_data or "{}"))
        route.fulfill(
            status=200,
            content_type="application/json",
            body=json.dumps({"session_id": "mocked"}),
        )

    def patch_session(route) -> None:
        patched.append(json.loads(route.request.post_data or "{}"))
        route.fulfill(status=200, content_type="application/json", body="{}")

    authed_page.route("**/api/sessions", create_session)
    authed_page.route("**/api/sessions/mocked", patch_session)
    authed_page.route(
        "**/api/sessions/mocked/photos",
        lambda r: r.fulfill(
            status=200,
            content_type="application/json",
            body=json.dumps({"added": [{"sequence_index": 1}], "photos": []}),
        ),
    )
    _navigate_collecting_errors(authed_page, base_url)

    authed_page.locator("#galleryInput").set_input_files(
        {"name": "p.jpg", "mimeType": "image/jpeg", "buffer": buf.getvalue()}
    )
    switch = authed_page.get_by_role("switch", name="Save to history")
    expect(switch).to_be_visible()
    expect(switch).to_have_attribute("aria-checked", "true")
    for _ in range(50):
        if created:
            break
        authed_page.wait_for_timeout(100)
    assert created and created[0].get("incognito") is False, created
    # The upload ran after the session was known client-side.
    expect(authed_page.locator("#thumbStrip li.thumb.ready")).to_have_count(1)
    expect(authed_page.locator("#captureHeadline")).to_have_text("")

    headline = authed_page.locator("#captureHeadline")
    switch.click()
    expect(switch).to_have_attribute("aria-checked", "false")
    expect(headline).to_contain_text("Not saved to History")
    surface(authed_page, "capture.take-not-saved")
    # The row's text toggles it too.
    label = authed_page.locator("#saveToHistoryLabel")
    label.click()
    expect(switch).to_have_attribute("aria-checked", "true")
    expect(headline).not_to_contain_text("Not saved")
    label.click()
    expect(switch).to_have_attribute("aria-checked", "false")
    for _ in range(50):
        if len(patched) == 3:
            break
        authed_page.wait_for_timeout(100)
    assert patched == [{"incognito": True}, {"incognito": False}, {"incognito": True}], patched


_SHOW_TOAST_JS = r"""async ([message, kind]) => {
  const url = performance.getEntriesByType('resource')
    .map((r) => r.name)
    .find((n) => /\/static\/state\.js(\?|$)/.test(n));
  const { toast } = await import(url);
  toast(message, kind);
  const el = document.getElementById('toast');
  const style = getComputedStyle(el);
  return {
    cls: el.className,
    live: el.getAttribute('aria-live'),
    background: style.backgroundColor,
    border: style.borderTopColor,
    visible: !el.hidden,
  };
}"""


def _channels(css_color: str) -> tuple[float, ...]:
    """RGB on 0-255 whatever the serialisation: ``rgb(...)`` is 0-255, but a
    ``color-mix()`` result comes back as ``color(srgb 0.1 0.5 0.2 / 0.9)``."""
    nums = tuple(float(n) for n in re.findall(r"[\d.]+", css_color)[:3])
    return tuple(n * 255 for n in nums) if css_color.startswith("color(") else nums


def test_toast_is_neutral_and_only_an_error_tints(
    authed_page: Page, base_url: str
) -> None:
    """Fleet COLOR-05: a success or info message never takes a colour; only a
    real error tints and is announced assertively. Drives the app's own
    ``toast`` (the stamped ``state.js`` the page already loaded, so the same
    module instance) and reads the painted result."""
    serve_separate_modules(authed_page, base_url)
    _navigate_collecting_errors(authed_page, base_url)
    authed_page.wait_for_load_state("networkidle")

    ok = authed_page.evaluate(_SHOW_TOAST_JS, ["Defaults saved.", "good"])
    assert ok["visible"]
    # The nav bar's glass: white or near-black, never a hue, border included.
    for part in ("background", "border"):
        r, g, b = _channels(ok[part])
        assert max(r, g, b) - min(r, g, b) < 24, f"toast {part} is tinted: {ok[part]}"
    assert "error" not in ok["cls"].split()
    assert ok["live"] == "polite"

    bad = authed_page.evaluate(_SHOW_TOAST_JS, ["Save failed", "error"])
    assert bad["live"] == "assertive"
    assert "error" in bad["cls"].split()
    r, g, b = _channels(bad["background"])
    assert r > g + 40 and r > b + 40, f"error toast is not danger-tinted: {bad['background']}"
