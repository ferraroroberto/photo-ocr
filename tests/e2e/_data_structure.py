"""Settings > Data structure, walked inside the Settings test: the rows, the
vendored sheet inside the app's own styles, its list and diagram, and Copy
Mermaid on a plain-http page. The viewer's behaviour is proven in
project-scaffolding; this proves the app's wiring leaves it whole.
``/api/schema`` is mocked."""

from __future__ import annotations

import json

from playwright.sync_api import Page, expect

from tests.e2e._surface import surface


def _column(name: str, pk: int = 0) -> dict:
    return {"name": name, "type": "INTEGER", "pk": pk, "not_null": False, "generated": False}


_DATABASES = [
    {"id": "search", "label": "Search index", "state": "ok", "reason": None,
     "tables": [
         {"name": "takes", "kind": "table", "indexes": [], "columns": [_column("id", 1)]},
         {"name": "lines", "kind": "table", "indexes": [], "columns": [_column("id", 1), _column("take_id")]},
     ],
     "links": [{"from": "lines", "columns": ["take_id"], "to": "takes", "to_columns": ["id"], "kind": "inferred",
                "one": False, "optional": True, "known": True}]},
    {"id": "usage", "label": "Usage log", "state": "unknown", "reason": "missing", "tables": None, "links": None},
]

# A plain-http page has no clipboard API, so the copy goes through a selected
# textarea. Recorded on the copy event, which says what was actually taken.
_PLAIN_HTTP_CLIPBOARD = """() => {
  Object.defineProperty(navigator, 'clipboard', { configurable: true, value: undefined });
  document.addEventListener('copy', () => { window.__copied = document.activeElement.value || ''; });
}"""


def mock_schema(page: Page) -> None:
    page.route("**/api/schema", lambda route: route.fulfill(
        status=200, content_type="application/json", body=json.dumps({"databases": _DATABASES}),
    ))


def walk_data_structure(page: Page) -> None:
    """From the open Settings pane; leaves it with the sheet closed."""
    sheet = page.locator("dialog.data-structure-sheet")
    rows = page.locator("#dataStructure .data-structure-row")
    expect(rows).to_have_count(2)
    expect(rows.first).to_contain_text("2 tables")
    expect(rows.last).to_contain_text("Unknown")

    rows.first.click()
    expect(sheet).to_contain_text("lines")
    page.evaluate(_PLAIN_HTTP_CLIPBOARD)
    sheet.locator(".schema-copy").click()
    page.wait_for_function("() => (window.__copied || '').startsWith('erDiagram')")
    expect(sheet.locator(".schema-status")).to_have_text("Mermaid copied")

    sheet.locator('[data-view="diagram"]').click()
    expect(sheet.locator(".schema-box")).to_have_count(2)
    surface(page, "settings.data-structure-sheet")
    # The card fills the sheet inside the screen: no strip shows under Done,
    # and nothing scrolls sideways.
    assert page.evaluate(
        """() => {
          const dialog = document.querySelector('.data-structure-sheet');
          const box = dialog.getBoundingClientRect();
          const card = dialog.firstElementChild.getBoundingClientRect();
          const body = dialog.querySelector('.schema-body');
          return box.left >= 0 && box.right <= innerWidth && box.top >= 0 && box.bottom <= innerHeight
            && Math.abs(box.bottom - card.bottom) <= 1 && body.scrollWidth <= body.clientWidth;
        }"""
    )

    # A closed dialog must be gone: an app `display` rule on it would keep it on screen.
    sheet.locator(".schema-done").click()
    expect(sheet).to_be_hidden()
