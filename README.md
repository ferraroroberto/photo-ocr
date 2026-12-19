# 📷 Photo OCR

Mobile-first photo OCR. Snap or upload N photos of a document, screen, email, or
page; a vision-capable model on your local LLM hub returns one clean,
deduplicated, copy-ready text. No preamble, no commentary, just the text.

Sister project to [`voice-transcriber`](../voice-transcriber) — same conventions,
same archive shape, same auth model, but for pixels instead of audio.

---

## What it does

- **Multi-photo capture / upload.** iOS Safari and Android Chrome both support
  `<input type="file" accept="image/*" capture="environment" multiple>`. Tap the
  shutter, capture overlapping shots of a long email, tap **Extract**.
- **Share into a take (Android).** Images shared to the installed app open
  as a new take ([docs/share-target.md](docs/share-target.md)).
- **Parallel multi-photo extraction.** Each photo goes to the local LLM hub
  as its own request (`extract_chunk_size`), a few at a time
  (`extract_concurrency`; backends the hub serializes, such as Gemini, go one
  by one). Python joins the outputs in sequence order and de-duplicates the
  lines repeated at each seam. There is no second LLM "stitch" call.
- **No all-or-nothing.** Each request has its own timeout and the run has an
  overall budget. A failed photo is retried once (optionally on
  `extract_fallback_model`). If it still fails, you get the text from the
  rest with a `[missing: photo N (NN.jpg) could not be read]` line where it
  belongs, and the status payload lists `missing_photos`. "Hub down" and
  "hub still working past the timeout" get distinct messages. Extraction
  requests name this app and feature to the hub (`X-Client-Id`), and a
  configured model the hub's `GET /v1/models` does not list is not called.
  A partly read
  take shows one **Retry missing** action (beside the result, and in its
  History row's menu) that re-reads only the unread photos, splices their
  text into place and re-collates — **Redo** still re-reads everything.
- **Live extract progress.** The webapp starts extraction as a background job
  and polls session status, so long takes show `Chunk i of N`, `Merging`, and
  the final result instead of freezing behind one long HTTP request.
- **Clean output discipline.** The system prompt forbids preamble, commentary,
  `"Photo 1:"` labels, and translation. The result is drop-in-clipboard-ready.
- **Fleet design canon.** The UI follows the fleet design system (tokens from
  `design.md`/`design.dark.md`), with Settings opened from a header gear rather than a
  tab; [docs/ux-surfaces.yaml](docs/ux-surfaces.yaml) lists every screen, pane, sheet and
  state (`python scripts/ux_surface_map.py` writes it as a readable page, not committed).
- **Searchable archive.** A search box on the History tab runs full-text search
  (SQLite FTS5) over every past extract — "find the bakery receipt". The index
  lives in `index.sqlite` under the runtime-data directory (`PHOTO_OCR_DATA_DIR`
  / `PHOTO_OCR_INDEX_PATH` / `FLEET_DATA_ROOT` override it, same resolution as
  the Usage log's `usage.sqlite3`), outside the repo, and rebuilds itself from
  `extracted.txt` on boot, so it can be deleted at any time. Toggle with
  `search_enabled` in `webapp_config.json`.
- **History + redo.** Every take lands in `archive/YYYY/MM/DD/HH-MM-SS-<id>/` (`PHOTO_OCR_ARCHIVE_DIR` moves that root; the throwaway webapps set it so they never open the live archive).
  Re-run with a different model from the History tab without re-capturing.
  History opens on search, then the takes under date overlines (Today,
  Yesterday, This week, then by month) and reloads whenever the tab opens.
  A row is one tap-to-copy row (the text first; when, exception chips for
  unread / failed / another calling app, then photos and model). Its ⋯
  opens the take sheet: the text, **Copy text**, **Retry N unread** (partly
  read takes only), **Redo with…** (pick the model) and **Delete take** last,
  behind a confirm. **Delete all saved takes** is in Settings › Storage.
- **Password from Settings.** Settings › Security › Password shows Set or Not
  set and opens the Set password sheet (the vendored `security-settings`
  group over `GET`/`POST /api/security/password`). A new password applies at
  once, no restart; a first one also creates the access token other devices
  sign in with. `python -m src.password set` stays as the fallback.
- **Data structure.** Settings › Data structure shows how the app's two SQLite
  files (search index, usage log) are built, read live and read-only: tables,
  columns, links, a diagram and **Copy Mermaid**. Never a row of data.
- **Startup update.** Once per start the app checks its remote; when the checkout
  is behind, a toast offers **Pull and restart** (one tap pulls, runs this repo's
  own `tray.bat --restart` and confirms the new build). Settings › Updates ›
  **Update automatically** (off by default, kept by the server) pulls at start and
  then offers **Restart**; nothing restarts without the tap. The check starts from
  `_lifespan`, so it runs whatever the FastAPI version does with an included
  router's startup handlers under a custom lifespan.
- **Pre-flight quality gate.** Each photo is scored on-device for blur,
  glare, and exposure the moment it's added — a bad shot gets an advisory
  label on its thumbnail and a one-tap Retake, before any hub round-trip is
  spent on it. Advisory only; never blocks Extract. Toggle with
  `quality_gate_enabled`.
- **No telemetry.** Images and text never leave your home PC except via the
  authenticated hub call, which itself goes to your own Google AI Pro / Claude
  subscription.

---

## Install

Follow [docs/start-here.md](docs/start-here.md): numbered steps from a fresh clone to a running app on Windows, with [local-llm-hub](../local-llm-hub) as the OCR backend, plus optional sign-in and phone access over Tailscale. How it works once it runs: [docs/quick-reference.md](docs/quick-reference.md).

The Tailscale HTTPS certificate is valid about 90 days and needs no calendar reminder: each webapp start (tray or `scripts/webapp.bat`) re-issues it when it is within 30 days of expiry.

---

## Day-to-day usage

### Tray (recommended)

```powershell
tray.bat
```

A system-tray icon appears. It spawns the webapp on `:8444` and stays resident.
If `webapp/cloudflared.yml` exists, the tray can also run a named Cloudflare
tunnel, which is **off by default**: the tray starts it only while
`webapp/tunnel_switch.json` says `{"on": true}` (with an optional `until`,
ISO-8601 with a UTC offset, after which it closes) and stops it when the
switch goes off. App Launcher's Settings > Security writes that file; the
tray checks it every few seconds, so no restart is needed. cloudflared logs
to `webapp/cloudflared.log`, capped at four files of 1 MB (the log and three rotated copies), and the saved tunnel URL is removed whenever the tunnel is off. Detail: `src/tunnel_switch.py`, `src/cloudflared_runner.py`.

- **Left-click** the tray icon → opens the webapp in your default browser.
- **Right-click** for the menu:
  - **📷 Open photo OCR** — opens the webapp.
  - **📋 Copy local URL** — clipboard the loopback URL (with `?token=…` if
    `auth_token` is set).
  - **📋 Copy Tailscale URL** — clipboard `https://<pc>.<tailnet>.ts.net:8444`
    (with `?token=…` if set). Resolves the full tailnet DNS name via
    `tailscale status --json`; greyed-out feedback if Tailscale isn't
    installed or logged in.
  - **📋 Copy Cloudflare URL** — clipboard the public URL from
    `webapp/last_tunnel_url.txt` (written by the tray when the named
    tunnel comes up).
  - **🔄 Restart webapp** — stop + start the webapp so a fresh pull is
    picked up without quitting the tray.
  - **ℹ️ Status** — popup with webapp state.
  - **🚪 Quit** — stops cloudflared (if running) and the webapp.

**Self-heal:** the initial webapp spawn at tray boot retries
with backoff (5s / 15s / 30s) instead of giving up after one attempt, and a
background health watchdog polls `/healthz` every 60s — a webapp that's
crashed and stopped listening is auto-respawned; one that's listening but not
answering (wedged) only alerts, since auto-killing a stuck process could mask
what's actually wrong (use **🔄 Restart webapp** for that case). Every spawn
goes through one respawn guard that owns the single webapp child the tray
started: while that child is alive inside its 5-minute startup window (longer
after a child that never got healthy), a failing probe means "still starting"
and nothing is spawned, and a later respawn stops the previous child and its
process tree first, so a slow boot never leaves several copies sharing the port.
**🔄 Restart webapp** is refused with a toast while the child is still starting. Every
start/retry/wedge/respawn/recovery event is logged to `webapp/watchdog.log`
(gitignored) — the tray's own `logging` output goes nowhere useful under
`pythonw` (no console), so this file is the actual diagnostic trail.

### Webapp without the tray

```powershell
scripts\webapp.bat
```

Runs `scripts/launcher.py webapp` in the foreground on the `webapp.host`/`webapp.port` from `config/config.json` (`:8444` by default). HTTPS if `webapp/certificates/`
exists, HTTP otherwise. Ctrl+C to stop.

### CLI (scripting / smoke tests)

```powershell
.\.venv\Scripts\python.exe scripts/launcher.py extract photo1.jpg photo2.jpg --model gemini_flash
```

Prints the extracted text to stdout. No archive, no session — quick one-off.

---

## Repo layout

Where new code goes, and why each top-level folder exists: [`docs/layout.md`](docs/layout.md).

```
photo-ocr/
├── setup.bat                    one-shot installer (creates .venv, deps)
├── tray.bat                     start the system-tray launcher
├── requirements.txt
├── requirements-dev.txt
├── pytest.ini
├── package.json                 (optional Vitest harness for the JS modules)
├── CLAUDE.md                    project instructions for coding agents
├── AGENTS.md                    one-line pointer to CLAUDE.md
├── README.md                    this file
├── src/                         logic layer — no UI imports
│   ├── app_config.py
│   ├── webapp_config.py
│   ├── image_utils.py           validate, EXIF-rotate, downscale, persist
│   ├── ocr_client.py            local-llm-hub /v1/messages client
│   ├── ocr_prompts.py           prompt library loader
│   ├── archive.py               dated session folders + retention
│   ├── archive_index.py         SQLite FTS5 full-text search index
│   ├── extract_job.py           chunked extraction job engine: locking,
│   │                            progress state machine, archive writes, search index
│   ├── extract_state.py         extraction phases, declared once
│   ├── cloudflared_runner.py    spawn/monitor the named tunnel
│   ├── tunnel_switch.py         whether the tunnel is switched on (webapp/tunnel_switch.json)
│   ├── no_window.py             NO_WINDOW helper for subprocess spawns
│   ├── runtime_files.py         writers for caller-named runtime paths; refuse a code folder
│   ├── static_versioning.py     cache-busting query param
│   ├── js_bundle.py             vendored ES-module bundle (esbuild, built at start) + modulepreload links for the shell
│   ├── compression.py           stream-safe gzip middleware for compressible responses
│   ├── login_alert.py           vendored login-guessing alert
│   ├── login_lockout.py         vendored per-client login lock-out
│   ├── password.py              vendored app password hash + setter
│   ├── security_routes.py       vendored GET/POST /api/security/password (Settings › Security)
│   ├── request_timing.py        vendored request-timing middleware and timed named pools
│   ├── usage_log.py             vendored local-only view/tap log router (SQLite; see Usage log)
│   ├── self_restart.py          vendored build-readout restart: the /api/restart router and its detached runner
│   ├── self_update.py           vendored update half: inspect and pull, called by self_restart.py
│   ├── build_info.py            vendored git sha of the checkout, read by restart_check
│   ├── health_routes.py         vendored GET /healthz + GET /api/version router
│   ├── local_caller.py          vendored "is this request from this PC" check
│   ├── restart_check.py         vendored one-command restart: runs tray.bat by absolute path, fails unless a new process serves HEAD
│   ├── safe_outbound.py         vendored SSRF-safe fetch the security ratchet's outbound rule points to
│   ├── webhook_replay.py        vendored webhook replay guard (seen ids plus a freshness window)
│   ├── schema_routes.py         vendored GET /api/schema: the structure of the SQLite files, never a row
│   └── runtime_data.py          resolves the machine-level SQLite data root
├── app/
│   ├── cli/                     argparse dispatcher
│   ├── webapp/                  FastAPI app + manager
│   │   ├── server.py            app factory, static mount, router includes
│   │   ├── middleware.py        bearer-token / loopback auth gate
│   │   ├── security_headers.py  frame / nosniff / referrer headers on every response
│   │   ├── pools.py             named worker pool for the long OCR extract jobs
│   │   ├── routers/             APIRouter per concern (misc, config, auth, sessions, search)
│   │   ├── manager.py
│   │   └── static/              PWA: index.html, ES-module JS, styles.css, icons
│   │       └── _vendored/       fleet components (nav · home-head · icons · card ·
│   │                            button · toast · build-watch · empty-state · base · text-size ·
│   │                            action-row · modal · sign-in · switch · icon-button · select-native ·
│   │                            segmented · page-foot · auto-update · usage-log · poll ·
│   │                            data-structure · settings-group · security-settings),
│   │                            copied verbatim from project-scaffolding
│   └── tray/                    system-tray launcher
├── config/
│   ├── config.json              app-level (log level, language hint)
│   ├── ocr_prompts.json         committed prompt library
│   ├── webapp_config.json       runtime UI prefs (gitignored)
│   └── webapp_config.sample.json
├── scripts/
│   ├── gen_icons.py             thin caller onto project-scaffolding's shared brand_gen.py (camera master)
│   ├── gen_tailscale_cert.py    HTTPS via `tailscale cert` (real LE leaf, `--check` auto-renew)
│   ├── gen_token.py             generate/rotate the bearer token
│   ├── launcher.py              entry point — `python scripts/launcher.py <command>`
│   ├── webapp.bat               standalone FastAPI on :8444
│   ├── webapp_tunnel_named.bat  webapp + named Cloudflare tunnel
│   ├── run_named_tunnel.py      uvicorn + cloudflared
│   ├── verify-before-ship.ps1   pre-ship gate: byte-compile + the ratchets + pytest + e2e
│   ├── box_lock_gate.ps1        holds fleet-config's shared box load lock for the whole gate run
│   ├── tray_lifecycle.ps1       vendored tray helper; tray.bat uses it when fleet-config's shared copy is absent
│   ├── ratchet_baseline.py      vendored sibling every ratchet loads: its baseline in .ratchets/, moved there once
│   ├── personal_data_ratchet.py vendored baseline-and-ratchet on personal data in tracked files
│   ├── security_ratchet.py      vendored baseline-and-ratchet over ruff's bandit codes, Semgrep and pip-audit
│   ├── security_rules.yaml      the scaffold's own Semgrep rules the security ratchet adds
│   ├── static_ratchet.py        vendored baseline-and-ratchet detector (jscpd + ruff)
│   ├── static_ratchet_gate.py   gate wrapper: only exit 0 passes, exit 3 = NOT CONFIRMED
│   ├── docs_ratchet.py          vendored baseline-and-ratchet on README size + docs history markers
│   ├── docs_ratchet_gate.py     gate wrapper: only exit 0 passes, exit 3 = NOT CONFIRMED
│   ├── structure_ratchet.py     vendored baseline-and-ratchet on file/function/directory size, layering and root layout
│   ├── structure_layout.py      vendored sibling of the structure ratchet: shape presets, extra roots and folder placement
│   ├── structure_band.py        vendored sibling of the structure ratchet: the near-limit warning band
│   ├── conventions_ratchet.py   vendored ratchet on convention rule hits; loads conventions_readers.py, conventions_state.py, conventions_hub.py
│   ├── comment_ratchet.py       vendored baseline-and-ratchet on #NNN issue references inside comments
│   ├── instruction_ratchet.py   vendored ratchet on CLAUDE.md/AGENTS.md prompt-audit hits + size cap; siblings instruction_frontmatter.py, instruction_repeats.py
│   ├── doc_refs_ratchet.py      vendored baseline-and-ratchet on unresolved repo paths/modules/links in docs
│   ├── dead_code_ratchet.py     vendored baseline-and-ratchet on unused functions/classes/variables
│   ├── runtime_write_ratchet.py vendored baseline-and-ratchet on writes resolving under a code folder, + the test-run probe
│   ├── runtime_write_resolve.py vendored sibling of the runtime write ratchet: the static path resolver
│   ├── usage_track_ratchet.py   vendored baseline-and-ratchet on untracked controls/sheets and built ids in the web UI, + the usage-log wiring
│   ├── usage_track_scan.py      vendored sibling of the usage track ratchet: the HTML and JS readers
│   ├── ux_surface_ratchet.py    vendored ratchet on `data-surface` ids vs the map; `ux_surface_map.py` renders the page
│   ├── design_lint_ratchet.py   vendored ratchet on design contract findings and in-app vendored edits
│   ├── windows_only_ratchet.py  vendored baseline-and-ratchet on tests that need Windows but lack the `windows_only` marker the Mac nightly deselects
│   ├── probe_fake_ratchet.py    vendored baseline-and-ratchet on process/port probes lacking a per-platform fake test
│   ├── request_budget_ratchet.py  vendored baseline-and-ratchet on polls, background loops, handler scans and default-pool use; sibling request_budget_scan.py holds the readers
│   ├── glossary_ratchet.py      vendored baseline-and-ratchet on words the fleet and repo glossaries avoid
│   ├── run-e2e.ps1              e2e leg runner (used by the pre-ship gate)
│   ├── design_review_synthetic.py  throwaway webapp for /design-review's synthetic and e2e runs
│   ├── disposable_webapp.py     free-port throwaway webapp shared by the e2e autoboot and the synthetic run
│   └── classify_e2e.py          branch-diff → e2e tier (skip/static/full)
├── assets/                      generated by scripts/gen_icons.py, committed
│   ├── tray/photo-ocr.ico            Windows tray icon (16/32/48/64/256)
│   └── stream-deck/photo-ocr-144.png Elgato Stream Deck button
├── webapp/
│   ├── cloudflared.sample.yml   committed tunnel config template
│   ├── cloudflared.yml          (gitignored — UUID + hostname)
│   └── certificates/            (gitignored)
├── archive/                     (gitignored — sessions on disk)
└── tests/                       pytest suite
```

---

## Architecture

```
┌─────────────────────────────────────────────────────────────────┐
│  iPhone / Android (PWA installed to Home Screen)                │
│                                                                 │
│  [🖼 Choose photos] [📷 Camera], N times, then [+] for more      │
│  ┌──────┐ ┌──────┐ ┌──────┐  tap one: move, retake, remove      │
│  │ #1   │ │ #2   │ │ #3   │                                    │
│  └──────┘ └──────┘ └──────┘                                    │
│  [🔍 Extract text]                                              │
│  ┌────────────────────────────────────────────────────┐         │
│  │ <extracted text — editable>                        │         │
│  └────────────────────────────────────────────────────┘         │
│  [📋 Copy text]  [New take]  then "3 photos ›" for the strip     │
└───────────────────────────────┬─────────────────────────────────┘
                                │ HTTPS, multipart upload
                                │ Bearer token + Cloudflare Access
                                ▼
┌─────────────────────────────────────────────────────────────────┐
│  Home PC                                                        │
│                                                                 │
│  photo-ocr webapp (FastAPI on :8444)                            │
│   ├── /api/extract                   single-shot: images→text   │
│   ├── /api/sessions                  create session             │
│   ├── /api/sessions/{id}/photos      append 1..N photos         │
│   ├── /api/sessions/{id}/extract     start OCR job              │
│   ├── /api/sessions/{id}/extract/status  poll chunk progress    │
│   ├── /api/sessions/{id}/redo        start re-run with new model│
│   ├── /api/sessions/{id}/retry-missing  re-read unread photos   │
│   ├── /api/sessions                  list (newest first)        │
│   ├── /api/sessions/{id}  PATCH      Save to history on / off   │
│   ├── /api/search                    full-text search (FTS5)     │
│   ├── /api/schema                      database structure       │
│   ├── /api/config, /api/login, /api/version, …                 │
│   └── archive/YYYY/MM/DD/<id>/  01.jpg…NN.jpg + extracted.txt   │
│                                                                 │
│  local-llm-hub  ──── /v1/messages (vision)  on :8000            │
│                                                                 │
│  cloudflared  ────  ocr.<your-domain>  (named tunnel)           │
└─────────────────────────────────────────────────────────────────┘
```

---

## Configuration

### `config/config.json` (committed)

The committed file sets `log_level` and `default_language_hint`. A `webapp` section moves the bind address or port:

```json
{
  "log_level": "INFO",
  "default_language_hint": null,
  "webapp": {
    "enabled": true,
    "host": "0.0.0.0",
    "port": 8444
  }
}
```

The `webapp` section is optional (all three keys default as shown). **This is the one home for the bind address and port** — both the tray/manager path (`tray.bat` → `app/webapp/manager.py`) and the headless `scripts/launcher.py webapp` CLI read it. To change the port either launch path listens on, set `webapp.port` here.

| Key | Default | Notes |
|---|---|---|
| `log_level` | `INFO` | Python logging level. |
| `default_language_hint` | `null` | Language hint passed to the OCR prompt (e.g. `"Spanish"`). `null` lets the model auto-detect. |
| `webapp.enabled` | `true` | Set to `false` to run the tray without starting the webapp. |
| `webapp.host` | `0.0.0.0` | Bind address used by the tray/manager. Change this to restrict access (e.g. `127.0.0.1`). |
| `webapp.port` | `8444` | Port used by the tray/manager. |

### `config/webapp_config.json` (gitignored)

Created on the first Settings change. Schema lives in
`config/webapp_config.sample.json`:

| Key | Default | Notes |
|---|---|---|
| `ocr_model_default` | `claude_opus` | Alias on the local-llm-hub. Fastest complete read in an 8-photo replay benchmark (29 s, vs 37 s on `claude_sonnet`; `gemini_flash`, which the hub runs one call at a time, read only 5 of 8 within the 900 s budget at 9–382 s per photo). |
| `ocr_models_available` | gemini × 3, claude × 3 | Drives the picker. |
| `ocr_prompt_default` | `verbatim-merge` | One of the entries in `config/ocr_prompts.json`. |
| `llm_hub_url` | `http://127.0.0.1:8000` | Local-llm-hub address. |
| `history_retention_days` | `30` | Sessions older than this are pruned on startup. |
| `max_photos_per_session` | `50` | Hard cap on photos per take. |
| `max_photo_dimension_px` | `2048` | Long-edge resize before sending to the hub. |
| `extract_chunk_size` | `1` | Photos per hub request. Requests of more than one photo overlap by one photo. |
| `extract_request_timeout_s` | `420` | Seconds one hub request may take before it is abandoned and retried. |
| `extract_run_budget_s` | `900` | Wall-clock budget for a whole extraction, retries included; photos still unread when it runs out are reported missing. |
| `extract_concurrency` | `4` | Hub requests in flight at once (1–16). Serialized hub backends (Gemini) always run one at a time. |
| `extract_fallback_model` | `""` | Model a failed photo retries on once. Empty = retry on the same model. |
| `single_shot_max_photos` | `8` | Max images the synchronous `POST /api/extract` consumable endpoint accepts (see [Consumable API](#consumable-api-vendor-the-ocr-into-other-apps)). Bigger takes use the async session flow. The cap in force is the smaller of this and `max_photos_per_session`. |
| `search_enabled` | `true` | Full-text search over the session archive (SQLite FTS5). `false` hides the search box and writes no index. |
| `quality_gate_enabled` | `true` | On-device pre-flight image quality gate. `false` skips client-side blur/glare/exposure scoring entirely. |
| `auth_token` | `""` | Empty = only this PC is served; every other device is refused. Set via `scripts/gen_token.py`, or created by the first password saved in Settings. |
| `auth_password` | `""` | Legacy password, used until Settings › Security or `python -m src.password set` stores a hash. |
| `telegram_bot_token`, `telegram_alert_chat_id` | `""` | Guessing-alert Telegram target; empty = log only. |

### `config/ocr_prompts.json` (committed)

Four entries ship by default: `verbatim-merge` (default), `structured-markdown`,
`plain-stripped`, `code-fenced`. Add more by appending entries — no code change.

---

## Bearer-token auth + password gate

The server never serves another device without auth. With no `auth_token` configured, only this PC (loopback) is served: every other caller, LAN, Tailscale or the Cloudflare tunnel, gets a `401` and startup logs a ❌ line saying so. To let other devices in, save a password in Settings › Security › Password on this PC (the first save also creates the token), or follow steps 7 and 8 of [docs/start-here.md](docs/start-here.md) from a terminal.

- Loopback requests bypass the gate, unless they come through the tunnel.
- Remote requests (Cloudflare tunnel) need the bearer token in the
  `Authorization` header; the page gets it by opening a `?token=…` link once
  or by signing in with the password. The API never reads a query string for
  a credential.
- Every response carries `X-Frame-Options: DENY`, `X-Content-Type-Options:
  nosniff` and `Referrer-Policy: same-origin` (`app/webapp/security_headers.py`).
- Failed password attempts are logged with client IP to `webapp/auth.log`.
- Repeated wrong passwords get a `429` and an alert; see [docs/login-lockout.md](docs/login-lockout.md).

---

## Persistent URL via named Cloudflare tunnel

Needs `cloudflared` on `PATH` (`winget install Cloudflare.cloudflared`). One-time setup:

```powershell
cloudflared tunnel login
cloudflared tunnel create ocr
cloudflared tunnel route dns ocr ocr.<your-domain>
copy webapp\cloudflared.sample.yml webapp\cloudflared.yml
# edit webapp\cloudflared.yml — fill in UUID + hostname
```

Once `webapp/cloudflared.yml` is in place, `tray.bat` spawns cloudflared
automatically alongside the webapp — the persistent URL (with `?token=…`
if a token is configured) is written to `webapp/last_tunnel_url.txt` so
the tray's **📋 Copy Cloudflare URL** reads from this file. Quitting the
tray stops the tunnel.

For headless / no-tray use, `scripts/webapp_tunnel_named.bat` does the same thing
in the foreground (uvicorn + cloudflared, Ctrl+C to stop).

Behind Cloudflare, set up an **Access policy** for the hostname so the
public URL is gated by your Google sign-in.

---

## Storage budget

50 photos × 2048 px long-edge JPEG q=85 ≈ 25 MB per take. At 5 takes/day for
30 days that's ~3.75 GB. The retention cleanup runs on every boot.

## Usage log

A local-only log of which views and controls get used, by device class; what it stores and never stores: [docs/usage-log.md](docs/usage-log.md).

---

## Verification

```powershell
.\.venv\Scripts\python.exe -m pytest -m "not smoke"
.\.venv\Scripts\python.exe -m py_compile scripts/launcher.py
```

The `smoke` marker is the slow live-tray bucket — see the Playwright section below. The rest of the suite uses `TestClient` + mocked hub responses.

### Playwright browser smoke tests

A `pytest-playwright` suite under `tests/e2e/` catches SPA boot regressions (JS errors, empty `<select>`s, broken settings toggle, sign-in sheet not opening) plus regression nets for past iPhone-only bugs (photo upload; the cache-header contract is pinned by the unit test `tests/test_webapp_cache_headers.py`, and the 398-day Apple cert cap by `tests/test_cert_lifetime.py`, which `cert_paths()` enforces) and the Capture photo sheet (move left/right, Retake/Keep on a quality-warned photo, Remove, all real 44px targets). A frozen-clock probe (`tests/e2e/test_request_budget.py`) holds the main page to the visible-minute request budget in `.fleet.toml` and to no requests while hidden. Instance selection is guarded by the vendor-verbatim `tests/e2e/_e2e_live_guard.py` (byte-identical across every adopter): a bare `pytest tests/e2e` with the tray up **refuses to run** with a guard message rather than silently adopting it; with the tray down it boots its own disposable instance instead. Set `PHOTO_OCR_E2E_LIVE=1` (`scripts/run-e2e.ps1` does) to explicitly *adopt* the live tray on `https://127.0.0.1:8444` for read-only smoke checks — this repo never kills it to satisfy the opt-in (`tray.bat --restart` owns that).

By default the suite runs in **two projections**: Chromium desktop and WebKit projected onto an iPhone 14 (viewport, user-agent, touch). WebKit is iOS Mobile Safari's engine family, so the second projection catches most "Safari is unhappy" regressions on Windows. Pin one engine with `--browser chromium` for a faster dev loop; a test tagged `@pytest.mark.desktop_only` skips the WebKit projection.

One-time setup:

```powershell
& .\.venv\Scripts\python.exe -m pip install -r requirements-dev.txt
& .\.venv\Scripts\python.exe -m playwright install chromium webkit
```

Then with the tray running (`tray.bat`):

```powershell
.\scripts\run-e2e.ps1
# or directly:
$env:PHOTO_OCR_E2E_LIVE = "1"
& .\.venv\Scripts\python.exe -m pytest -m smoke -v tests/e2e
```

Without a tray, a bare run already boots its own disposable webapp on a free port (the live-tray port being free means nothing to adopt). `--e2e-autoboot` (or `PHOTO_OCR_E2E_AUTOBOOT=1`) forces that same disposable path unconditionally, regardless of whether a tray is running — this is what the pre-ship gate uses, so it never touches a live tray.

### Verifying changes before ship

`scripts/verify-before-ship.ps1` is the single pre-ship gate: it byte-compiles `app`/`src`/`tests`, runs thirteen ratchets (static, docs, structure, conventions, comment, instruction, doc refs, dead code, runtime write, usage track, request budget, windows only, personal data) plus the ux surface check and the design lint, runs the non-e2e pytest suite, then runs the Playwright e2e suite (Chromium + WebKit/iPhone, proportionate to the diff) against a disposable webapp it boots itself on a free port. See [docs/gate.md](docs/gate.md) for what each ratchet checks and its config/baseline files.

```powershell
powershell.exe -File scripts/verify-before-ship.ps1
```

Exits non-zero on the first failure, output left visible; ends on `GATE-RESULT: PASS` or `GATE-RESULT: FAIL` (assert on it when piping). Re-runnable with no manual cleanup. Any change under `app/webapp/` must pass it before being declared done. Use Windows PowerShell 5.1 (`powershell.exe`), not `pwsh` — the default `pwsh` on PATH is a 0-byte WindowsApps reparse stub that fails non-interactively.

---

## Consumable API: vendor the OCR into other apps

photo-ocr is the canonical local **image→text** service in the fleet — the pixel counterpart to `voice-transcriber` (audio→text) and `local-llm-hub` (the LLM plane). Any app on the same PC can hand it images and get clean text back over loopback, no auth, instead of re-implementing the capture → chunk → vision-hub → merge stack.

The simplest path is one call:

```bash
curl -sk -X POST "https://127.0.0.1:8444/api/extract?model=claude_opus" \
  -F files=@screenshot.png | jq -r .text
```

Every externally-triggered extraction lands in History attributed to its caller (pass `?source=app-launcher`), so History stays the fleet's single source of truth for all OCR — searchable and recoverable, not just PWA takes.

Full contract — single-shot **and** the async progress-polling flow, base-URL/TLS/auth, source attribution, error table, and examples — is in **[`docs/consuming-the-session-api.md`](docs/consuming-the-session-api.md)**. First consumer: app-launcher's Coding-terminal "paste screenshot" button.

---

## Sister projects

- [`voice-transcriber`](../voice-transcriber) — voice → text via whisper.cpp +
  optional LLM polish. Shares conventions, archive shape, auth model.
- [`local-llm-hub`](../local-llm-hub) — the inference plane on `:8000` that
  both apps call.
