# Quick reference: how Photo OCR works

Photo OCR turns photos of a document, screen or page into one clean, copy-ready text. A phone or desktop browser uploads the photos to a web app on the home PC, which asks a vision model on the local LLM hub to read them. Installing it: [start-here.md](start-here.md).

## Processes

| Process | Started by | Does |
|---|---|---|
| Tray (`scripts/launcher.py tray`) | `tray.bat` | Owns the webapp: starts it, checks `/healthz`, respawns it if it stops listening |
| Webapp (`python -m app.webapp.serve`) | the tray, or `scripts\webapp.bat` without it | Serves the UI and the API, and runs extraction jobs on its own worker pool |
| `cloudflared` (optional) | the tray, when `webapp/cloudflared.yml` exists | Public address through a named tunnel |
| [local-llm-hub](https://github.com/ferraroroberto/local-llm-hub) | its own repo | The OCR backend: the only thing that runs a model |

## Ports

| Port | Serves | Notes |
|---|---|---|
| 8444 | The webapp | Set by `webapp.port` in `config/config.json`. HTTPS (HTTP/2) when `webapp/certificates/` holds a certificate, plain HTTP otherwise |
| 8000 | The OCR hub, over `/v1/messages` | Another repo's process; the address is `llm_hub_url` in `config/webapp_config.json` |

## From photo to text

1. The page creates a session and uploads the photos; each is rotated, resized and saved in that session's folder.
2. Extract starts a background job. Each photo goes to the hub as its own request, a few at a time.
3. The webapp joins the answers in order, removes lines repeated at the seams and writes `extracted.txt`.
4. The page polls the job's status until it ends, then shows the text. Phases: [extract-phase-state.md](extract-phase-state.md).

A restart ends any running job; the next start settles those sessions as interrupted.

## Where state lives

| State | Location | Notes |
|---|---|---|
| Takes: photos, text, hub request and response | `archive/YYYY/MM/DD/<time>-<id>/` | Pruned at start after `history_retention_days`; `PHOTO_OCR_ARCHIVE_DIR` moves it |
| Search index and usage log | `index.sqlite`, `usage.sqlite3` in the runtime-data directory, outside the repo | Resolved by `src/runtime_data.py`. The index is rebuilt from the archive at start |
| Bind address, port, log level | `config/config.json` | Committed |
| Settings, model choice, hub address, token | `config/webapp_config.json` | Not committed; defaults apply until it exists |
| Password hash | `config/app_password.json` | Not committed |
| Auto-update choice, last restart's record | `restart/` in the runtime-data directory | Written by the app |
| OCR prompts | `config/ocr_prompts.json` | Committed |
| Certificate and tunnel config | `webapp/certificates/`, `webapp/cloudflared.yml` | Not committed |
| Logs | `webapp/watchdog.log` (starts and respawns), `webapp/auth.log` (password attempts) | The tray discards the server's console output; `scripts\webapp.bat` shows it |
| In the browser | Sign-in token, theme and text size, images shared into the app and not yet opened | Per device |

## Restart matrix

The restart command, run in the repo root (it needs the shared tray helper from `fleet-config`):

```powershell
.\.venv\Scripts\python.exe -m src.restart_check restart --port 8444
```

Without that helper, quit the tray from its menu and run `.\tray.bat`.

| You changed | Restart |
|---|---|
| Python under `src/` or `app/`, or static files under `app/webapp/static/` | The restart command; then reload the page |
| `config/config.json` or `webapp/cloudflared.yml` | The restart command (the tray reads both when it starts) |
| `config/webapp_config.json` by hand, or the token | The restart command, or **Restart webapp** in the tray menu |
| Settings in the app, the password, `config/ocr_prompts.json` | Nothing |
| The certificate in `webapp/certificates/` | The restart command, or **Restart webapp** in the tray menu |
| Docs | Nothing |

`GET /api/version` returns the commit the running process serves (`git_sha`). Compare it with `git rev-parse --short HEAD` before calling a change live.

The Tailscale certificate lasts about 90 days. Each webapp start renews it when it is within 30 days of expiry.

## Go deeper

- [architecture.mmd](architecture.mmd): the diagram of the parts and how they connect.
- [layout.md](layout.md): where code goes.
- [consuming-the-session-api.md](consuming-the-session-api.md): the API, loopback and token rules, and use from other apps.
- [photo-upload-state.md](photo-upload-state.md) and [extract-phase-state.md](extract-phase-state.md): the states of a photo and of a read.
- [login-lockout.md](login-lockout.md): what repeated wrong passwords do.
- [usage-log.md](usage-log.md): what the usage log stores.
- [gate.md](gate.md): the check a change passes before it ships.
