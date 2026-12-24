"""Browser regression for "Retry missing" (#168, #195): a partly read take
shows one tinted action in the result card naming the unread count (and the
header says so), a click re-reads only the unread photos, and the outcome is
one toast. A refused retry says why on the card and can be tried again.

The real SPA and the real photo upload run; only the OCR job endpoints are
intercepted, so the test is deterministic and never touches the hub. The
photo is a synthetic fill, never a real document.
"""

from __future__ import annotations

import io
import json
import re

import pytest
import requests
from playwright.sync_api import Page, Route, expect

from tests.e2e._http import SESSION
from tests.e2e._surface import surface

pytestmark = pytest.mark.smoke

_PARTIAL = "page 1\n[missing: photo 2 (02.jpg) could not be read]\npage 3"
_WHOLE = "page 1\npage 2\npage 3"


def _jpeg_bytes() -> bytes:
    pil = pytest.importorskip("PIL.Image", reason="Pillow needed for the upload test")
    buf = io.BytesIO()
    pil.new("RGB", (320, 240), color=(180, 190, 200)).save(buf, format="JPEG")
    return buf.getvalue()


def _session_ids(base_url: str) -> set:
    res = SESSION.get(f"{base_url}/api/sessions?limit=50&offset=0", timeout=5)
    res.raise_for_status()
    return {s["session_id"] for s in res.json().get("sessions", [])}


def _status(phase: str, extracted: str, missing: list) -> dict:
    return {
        "session_id": "mocked",
        "phase": phase,
        "chunks_total": 1,
        "chunks_done": 1,
        "model": "gemini_flash",
        "prompt_id": "verbatim-merge",
        "duration_s": 3.2,
        "extract_succeeded": True,
        "extracted_chars": len(extracted),
        "error": None,
        "reused": False,
        "missing_photos": missing,
        "retry_error": None,
        "extracted": extracted,
    }


def test_retry_missing_appears_only_when_photos_are_missing_and_fills_the_gap(
    authed_page: Page, base_url: str
) -> None:
    before = _session_ids(base_url)
    retried = False
    refusals = ["hub unreachable"]  # the first retry is refused

    def json_route(body: dict):
        def handler(route: Route) -> None:
            route.fulfill(
                status=200, content_type="application/json", body=json.dumps(body)
            )
        return handler

    def handle_status(route: Route) -> None:
        if retried:
            body = _status("succeeded", _WHOLE, [])
        else:
            body = _status("succeeded", _PARTIAL, ["02.jpg"])
        route.fulfill(
            status=200, content_type="application/json", body=json.dumps(body)
        )

    def handle_retry(route: Route) -> None:
        nonlocal retried
        if refusals:
            route.fulfill(
                status=503,
                content_type="application/json",
                body=json.dumps({"detail": refusals.pop()}),
            )
            return
        retried = True
        route.fulfill(
            status=200,
            content_type="application/json",
            body=json.dumps(_status("queued", _PARTIAL, ["02.jpg"])),
        )

    try:
        authed_page.route(
            "**/api/sessions/*/extract",
            json_route(_status("queued", "", [])),
        )
        authed_page.route("**/api/sessions/*/extract/status", handle_status)
        authed_page.route("**/api/sessions/*/retry-missing", handle_retry)
        authed_page.goto(f"{base_url}/", wait_until="domcontentloaded")
        authed_page.wait_for_selector("#extractBtn", state="attached", timeout=5_000)

        retry = authed_page.locator("#retryMissing")
        expect(retry).to_be_hidden()

        authed_page.set_input_files(
            "#galleryInput",
            files=[
                {"name": "take.jpg", "mimeType": "image/jpeg", "buffer": _jpeg_bytes()}
            ],
        )
        expect(authed_page.locator("#thumbStrip li.thumb.ready")).to_have_count(
            1, timeout=10_000
        )
        authed_page.locator("#extractBtn").click()

        expect(authed_page.locator("#extracted")).to_have_value(_PARTIAL, timeout=5_000)
        expect(retry).to_be_visible()
        expect(retry).to_have_text("Retry 1 unread")
        expect(retry).to_have_class(re.compile(r"\bbutton-tint\b"))
        expect(authed_page.locator("#captureHeadline")).to_contain_text("1 photo unread")
        surface(authed_page, "capture.result-partial")

        retry.click()
        error = authed_page.locator("#takeError")
        expect(error).to_contain_text("hub unreachable")
        surface(authed_page, "capture.error")

        retry.click()

        expect(authed_page.locator("#extracted")).to_have_value(_WHOLE, timeout=5_000)
        expect(retry).to_be_hidden()
        expect(error).to_be_hidden()
        expect(authed_page.locator("#captureHeadline")).not_to_contain_text("unread")
        expect(authed_page.locator("#toast")).to_contain_text("All photos read")
    finally:
        for sid in _session_ids(base_url) - before:
            try:
                SESSION.delete(f"{base_url}/api/sessions/{sid}", timeout=5)
            except requests.RequestException:
                pass


def test_retry_missing_is_hidden_once_the_strip_is_reordered(
    authed_page: Page, base_url: str
) -> None:
    """A reorder renumbers the files, so the unread name would point at another
    photo; the server refuses the retry (409) and the card stops offering it
    (#208). Extract again re-reads the take and brings it back."""
    before = _session_ids(base_url)

    def handle_extract(route: Route) -> None:
        route.fulfill(
            status=200,
            content_type="application/json",
            body=json.dumps(_status("queued", "", [])),
        )

    def handle_status(route: Route) -> None:
        route.fulfill(
            status=200,
            content_type="application/json",
            body=json.dumps(_status("succeeded", _PARTIAL, ["02.jpg"])),
        )

    try:
        authed_page.route("**/api/sessions/*/extract", handle_extract)
        authed_page.route("**/api/sessions/*/extract/status", handle_status)
        authed_page.goto(f"{base_url}/", wait_until="domcontentloaded")
        authed_page.wait_for_selector("#extractBtn", state="attached", timeout=5_000)

        photo = {"name": "p.jpg", "mimeType": "image/jpeg", "buffer": _jpeg_bytes()}
        authed_page.set_input_files("#galleryInput", files=[photo, photo])
        expect(authed_page.locator("#thumbStrip li.thumb.ready")).to_have_count(
            2, timeout=10_000
        )
        authed_page.locator("#extractBtn").click()

        retry = authed_page.locator("#retryMissing")
        expect(retry).to_be_visible(timeout=5_000)

        # Move photo 2 left, then come back to the result.
        authed_page.locator("#showPhotos").click()
        authed_page.locator("#thumbStrip .thumb-select").nth(1).click()
        sheet = authed_page.locator("dialog.photo-sheet-dialog")
        sheet.get_by_role("button", name="Move left").click()
        authed_page.keyboard.press("Escape")
        authed_page.locator("#showText").click()

        expect(authed_page.locator("#extracted")).to_have_value(_PARTIAL)
        expect(retry).to_be_hidden()

        # Extract again re-reads the take, so the unread name is current again.
        authed_page.locator("#showPhotos").click()
        authed_page.locator("#extractBtn").click()
        expect(retry).to_be_visible(timeout=5_000)
    finally:
        for sid in _session_ids(base_url) - before:
            try:
                SESSION.delete(f"{base_url}/api/sessions/{sid}", timeout=5)
            except requests.RequestException:
                pass
