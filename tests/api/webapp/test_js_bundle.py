"""The shell and the bundle route around the vendored ES-module bundle.

esbuild is never run: a fake build writes what it writes for a tiny graph, so
these pin the app's wiring (the route, the marker expansion, the stamps, the
cookie opt-out), not the bundler (the vendored component's own tests do that).
"""

from __future__ import annotations

import json
import re
from pathlib import Path

from fastapi.testclient import TestClient

from app.webapp.routers._helpers import BUILD_INFO, STATIC_DIR
from app.webapp.routers.misc import UNBUNDLED_COOKIE
from src.js_bundle import BUNDLE_DIR, JsBundleHost

_SOURCE_PRELOAD = re.compile(rf'rel="modulepreload" href="/static/(?!{BUNDLE_DIR})')


def _fake_esbuild(static_dir: Path, out_dir: Path, entry: str) -> None:
    out_dir.mkdir(parents=True)
    (out_dir / "main.js").write_text('import "./chunk-AAAA.js";\n', encoding="utf-8")
    (out_dir / "chunk-AAAA.js").write_text("export const a = 1;\n", encoding="utf-8")
    out = "../cache/x"
    (out_dir / "meta.json").write_text(
        json.dumps({"outputs": {
            f"{out}/main.js": {"entryPoint": "main.js", "imports": [
                {"kind": "import-statement", "path": f"{out}/chunk-AAAA.js"}]},
            f"{out}/chunk-AAAA.js": {"imports": []},
        }}),
        encoding="utf-8",
    )


def _bundled(client: TestClient, tmp_path: Path) -> None:
    host = JsBundleHost(
        STATIC_DIR, tmp_path / "bundle-cache", BUILD_INFO.fleet_hash, run=_fake_esbuild
    )
    host.start().join(timeout=10)
    assert host.bundle is not None
    client.app.state.js_bundle = host


def test_shell_names_the_module_graph_before_any_bundle(client: TestClient) -> None:
    html = client.get("/").text
    stamp = BUILD_INFO.fleet_hash
    assert f'<link rel="modulepreload" href="/static/main.js?v={stamp}">' in html
    assert f'<script type="module" src="/static/main.js?v={stamp}">' in html
    assert BUNDLE_DIR not in html
    assert "@modulepreload" not in html
    assert client.get(f"/static/{BUNDLE_DIR}/main.js").status_code == 404


def test_shell_runs_on_the_bundle_once_built(client: TestClient, tmp_path: Path) -> None:
    _bundled(client, tmp_path)
    html = client.get("/").text
    stamp = BUILD_INFO.fleet_hash
    assert f'<script type="module" src="/static/{BUNDLE_DIR}/main.js?v={stamp}">' in html
    for chunk in ("main.js", "chunk-AAAA.js"):
        assert f'<link rel="modulepreload" href="/static/{BUNDLE_DIR}/{chunk}?v={stamp}">' in html
    assert not _SOURCE_PRELOAD.search(html)

    served = client.get(f"/static/{BUNDLE_DIR}/chunk-AAAA.js")
    assert served.status_code == 200
    assert served.headers["content-type"].startswith("text/javascript")
    assert "immutable" in served.headers["cache-control"]
    assert client.get(f"/static/{BUNDLE_DIR}/missing.js").status_code == 404


def test_the_unbundled_cookie_serves_the_separate_modules(
    client: TestClient, tmp_path: Path
) -> None:
    _bundled(client, tmp_path)
    client.cookies.set(UNBUNDLED_COOKIE, "1")
    html = client.get("/").text
    assert f'<script type="module" src="/static/main.js?v={BUILD_INFO.fleet_hash}">' in html
    assert BUNDLE_DIR not in html


def test_the_etag_changes_when_the_bundle_lands(client: TestClient, tmp_path: Path) -> None:
    before = client.get("/").headers["etag"]
    _bundled(client, tmp_path)
    after = client.get("/").headers["etag"]
    assert before != after
    assert client.get("/", headers={"if-none-match": before}).status_code == 200
    assert client.get("/", headers={"if-none-match": after}).status_code == 304
