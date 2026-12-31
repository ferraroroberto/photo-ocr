# Project Instructions

Canonical agent instructions; other agents use the `AGENTS.md` pointer.

## This repository
Mobile-first photo OCR — capture/upload N photos of a document, screen, or page; a vision-capable model on the local LLM hub returns one clean, deduplicated, copy-ready text. Sister project to `voice-transcriber` (same conventions, archive shape, auth model), for pixels instead of audio. See `README.md` for setup, layout, and usage.

**Project specifics:**

- **Stack:** FastAPI + vanilla JS — **not** Streamlit; do not introduce Streamlit.
- **Config & secrets:** there is no `.env`. Project config lives in `config/config.json` (committed) and runtime UI prefs + secrets (`auth_token`, legacy `auth_password`) in `config/webapp_config.json` (gitignored); the login password's hash in `config/app_password.json` (gitignored, set from Settings › Security or with `python -m src.password set`).
- **Verification — webapp boot check:** `& .\.venv\Scripts\python.exe -m app.webapp.serve --host 127.0.0.1 --port 8444` then `curl http://127.0.0.1:8444/healthz`.
- **Pre-ship gate:** any change under `app/webapp/` (or the webapp-facing `src/` modules) must pass `powershell.exe -File scripts/verify-before-ship.ps1` before it is declared done. Use Windows PowerShell 5.1 (`powershell.exe`, or absolute `C:/Windows/System32/WindowsPowerShell/v1.0/powershell.exe`), not `pwsh` (a 0-byte WindowsApps stub that fails non-interactively).
- **e2e runtime contract:** the e2e leg of the pre-ship gate collects 28 nodes from 14 test functions (Chromium + WebKit/iPhone, auto-booted): 26 executed, 2 skipped by design (the iPhone-projection check runs on WebKit only, the share-target check on Chromium only; the 398-day cert cap is a unit test, `tests/test_cert_lifetime.py`). The full suite runs on 4 pytest-xdist workers, each with its own throwaway webapp and log; a red that shows only under workers is shared state, not a flake. Measured 2026-12-31: the e2e suite takes 38 to 54 s on 4 workers and 72 to 84 s serial (three runs each, box shared with other lanes). Investigate a gate that takes over ~120 s; a test that sleeps or polls in real time belongs on the page clock (`page.clock`), not a timer. The gate writes JUnit to `webapp/e2e-junit.xml` (gitignored), declared as `[e2e] junit_xml` in `.fleet.toml` for `/e2e-audit`. The gate routes the e2e leg on the branch diff vs `origin/main` through the vendored `scripts/classify_e2e.py` (rules in `.fleet.toml` `[e2e]`): `skip` (docs / markdown / desktop assets only) skips the leg and prints the tier and reason, `static` runs the declared smoke slice (`tests/e2e/shell/test_smoke.py`, Chromium), `full` runs the whole suite; a classifier error or a missing/unknown tier falls back to `full` with its own message, and `CI=true` in the environment forces `full`. Counts and timings describe a `full` run; a skipped leg writes no JUnit, so `webapp/e2e-junit.xml` is the last run that did.
- **Ratchets:** vendored scripts, rules in `.fleet.toml [<name>_ratchet]`, baseline `.ratchets/<name-with-hyphens>.json`; static and docs run through `python -m scripts.static_ratchet_gate` / `python -m scripts.docs_ratchet_gate`, the others run directly. The rule, its exit codes and how to fix a hit are in `docs/<name>-ratchet.md`; fix at the source rather than raising a baseline.
  - `[static_ratchet]`: `docs/ratchets/code/static-ratchet.md`. Needs Node and `ruff` in the `.venv` (`requirements-dev.txt`).
  - `[comment_ratchet]`: `docs/ratchets/code/comment-ratchet.md`.
  - `[docs_ratchet]`: `docs/ratchets/writing/docs-ratchet.md`.
  - `[structure_ratchet]`: `docs/ratchets/code/structure-ratchet.md`. Shape `webapp-tray`, no extra roots; where new code goes: `docs/layout.md`.
  - `[instruction_ratchet]`: `docs/ratchets/writing/instruction-ratchet.md`. No skills folder.
  - `[doc_refs_ratchet]`: `docs/ratchets/writing/doc-refs-ratchet.md`. Another service's port (`:8000`, `:9221`) is declared in `allow_refs`.
  - `[dead_code_ratchet]`: `docs/ratchets/code/dead-code-ratchet.md`.
  - `[conventions_ratchet]`: `docs/ratchets/code/conventions-ratchet.md`. Local: `secret-compare` and `git-wrapper` stay off because the repo has no helper for either.
  - `[runtime_write_ratchet]`: `docs/ratchets/safety/runtime-write-ratchet.md`.
  - `[usage_track_ratchet]`: `docs/ratchets/web/usage-track-ratchet.md`.
  - `[ux_surface_ratchet]`: `docs/ratchets/web/ux-surface-ratchet.md`.
  - `[design_lint_ratchet]`: `docs/ratchets/web/design-lint-ratchet.md`.
  - `[request_budget_ratchet]`: `docs/ratchets/web/request-budget-ratchet.md`. Local: blocking work runs on named pools (`app/webapp/pools.py`) and the middleware is `src/request_timing.py`; the runtime half is `tests/e2e/shell/test_request_budget.py`.
  - `[windows_only_ratchet]`: `docs/ratchets/testing/windows-only-ratchet.md`. Gate placement and rules: `docs/gate.md`.
  - `[probe_fake_ratchet]`: `docs/ratchets/testing/probe-fake-ratchet.md`. A `MAC_NIGHTLY: unverified` line goes into the finish report as unverified.
  - `[personal_data_ratchet]`: `docs/ratchets/safety/personal-data-ratchet.md`. `LICENSE` is excluded.
  - `[glossary_ratchet]`: `docs/ratchets/writing/glossary-ratchet.md`.
  - `[port_host_ratchet]`: `docs/ratchets/machine/port-host-ratchet.md`.
  - `[clean_tree_ratchet]`: `docs/ratchets/machine/clean-tree-ratchet.md`. The smoke is `scripts/start_smoke.py`.
- **Design inventory (fleet-config#1383):** every surface a test opens carries `surface(page, "<tab>.<surface>")` (vendored `tests/e2e/_surface.py`, `[vendored] surface_capture`; `[design.review] theme_storage_key = "photo-ocr.theme"` lets it flip the app's explicit theme). It is inert on every normal run. `/design-review measure photo-ocr --e2e` arms it on the throwaway webapp `scripts/design_review_synthetic.py` declares (`[design.review.synthetic]`, never the live `:8444`) and keeps only the tests whose **own body** calls `surface(` (a call inside a helper does not select its test). A new sheet or state a test opens takes one `surface(...)` call beside its last assertion; `measure --e2e` must keep reporting zero not-walked overlays. Tag a transient toast or a popover that closes on scroll only when the test does nothing with it afterwards. <!-- term-app-exempt: this app's fixed identifier -->
- **UX surface map:** a change to a surface updates `docs/ux-surfaces.yaml` in the same PR. Every secondary sheet is opened through `openSheet` / `confirmSheet` (`app/webapp/static/sheet.js`; the vendored data-structure sheet alone builds and stamps its own), whose call site stamps its id: `sheet.dialog.dataset.surface = '<id>'`, or `onOpen` for a confirm. Ids match the e2e `surface(page, "<id>")` names; a variant of one surface (a warned photo, a partly read result) is listed in its entry's `states`, and one a test captures under its own name also gets a `root: none:` entry.
- **Restart and verify before hand-off:** no hot-reload — edits do nothing until the `:8444` process restarts. Canonical restart: **`.\.venv\Scripts\python.exe -m src.restart_check restart --port 8444` (`./.venv/Scripts/python.exe` in Git Bash; same in every shell; run it in the foreground)** — it runs this checkout's `tray.bat --restart` by absolute path (orphan-proof: kills the tray subtree, reclaims `:8444` by PID scoped to this repo's `.venv`, starts fresh) and exits non-zero unless a different process serves `HEAD`. Never type the bare `tray.bat --restart`: it is not found from any shell here (by hand only `.\tray.bat` in PowerShell, `./tray.bat` in Git Bash), and Git Bash `cmd.exe /c "tray.bat --restart"` exits 0 having restarted nothing. Don't hand-roll the kill (misses an orphaned port holder). By-hand fallback only: kill the process listening on `:8444` (`Get-NetTCPConnection -LocalPort 8444`) — never a blanket `pythonw`/`python` kill, sister apps must survive — then relaunch via `tray.bat`. **Confirm the new build is live** via `curl -k https://127.0.0.1:8444/healthz` (200) before handing off. (The tray-launched webapp serves **HTTPS** with a `.ts.net` cert from `tailscale cert`, hence `-k`/`https` — plain `http://` fails at TLS and reads as a false "not live". The manual boot-check above is plain `http` on purpose.)

## UX surface
*Design-conformance gate read by `/issue-{start,finish,yolo}` (`project-scaffolding#83`); live, parseable block.*

- design spec applies: yes        # `no` = permanent no-op; this is a real PWA
- paths:
  - app/webapp/static/**/*.css
  - app/webapp/static/**/*.{js,html}
- key views:                      # single tabbed SPA served at `/`
  - /          (Capture / History tabs behind the vendored bottom-tab nav; Settings opens from the header gear)

## Internal architecture

[`docs/architecture.mmd`](docs/architecture.mmd) is a hand-authored Mermaid diagram of this repo's structure (`app/cli`, `app/tray`, `app/webapp`, `src/`, `config/`, `scripts/`, `archive/`, `tests/`, external `local-llm-hub`/`cloudflared`/Tailscale). Update it in the same PR as any material structural change (router added/moved, `src/` module relocated, new external dependency) — same anti-staleness contract as `.fleet.toml`'s description (`ferraroroberto/fleet-config#256`). Not auto-generated or gate-covered.

## CI expectations
- No hosted workflow. The Mac nightly is the one CI: project-scaffolding's `nightly-mac` reads `[ci.nightly]` in `.fleet.toml`, builds a fresh `.venv` with only the committed `config/*.sample.*` seeded, then runs the unit tests (without `windows_only`), the e2e suite on WebKit with the iPhone projection and an iOS Simulator Safari smoke of `/`. It runs when `main` has moved since the last green night, and every Sunday (procedure: project-scaffolding `docs/mac-runner.md`).
- **Advisory, not a merge gate.** A PR or a push starts no run, so `/issue-finish` has none to wait on. A red night opens a `main's nightly gate is red` issue here, which the next green night closes.
- The local gate is the per-change contract and the only cover for `windows_only` tests, the Chromium projection, byte-compile and the ratchet stages.

## Naming

Before naming anything, read the fleet glossary (`docs/fleet-glossary.md`) and this repo's `GLOSSARY.md`. The glossary ratchet (`fleet_ratchets.glossary_ratchet`) in the gate fails a new use of a word either lists under _Avoid_.
