# Start here: install and run Photo OCR

This page takes Photo OCR from a fresh clone to a running app, one step at a time. Each step has a command, a check that it worked, and what to do if it did not. Commands are for PowerShell; from step 2 on they run in the repo root. How the app works once it runs: [quick-reference.md](quick-reference.md).

Steps 1 to 6 give a working app on this PC. Steps 7 and 8 add sign-in, and steps 9 to 13 put it on a phone; both are optional.

## 1. Check the prerequisites

You need Windows 10 or 11, `git`, and Python 3.11 or newer on `PATH`. The `.bat` launchers are Windows-only.

```powershell
git --version
py -3 --version
where.exe python
```

- **Check:** `git` prints a version, Python prints 3.11 or newer, and `where.exe` prints a path (`setup.bat` calls `python`).
- **If it fails:** install Git from git-scm.com or Python from python.org (with "Add python.exe to PATH" ticked), open a new terminal and run the check again.

## 2. Clone and set up

```powershell
# term-app-exempt: the public clone address of this repository
git clone https://github.com/ferraroroberto/photo-ocr.git
cd photo-ocr  # term-app-exempt: the folder git clone creates
.\setup.bat
```

`setup.bat` creates `.venv` and installs `requirements.txt`.

- **Check:** the run ends with `Setup complete` and `$LASTEXITCODE` is `0`.
- **If it fails:** the last lines name the failing command (creating `.venv` or a `pip install`). Fix that cause and run `.\setup.bat` again; it keeps an existing `.venv`.

## 3. Check the OCR hub

The app reads photos through [local-llm-hub](https://github.com/ferraroroberto/local-llm-hub), which must be running on this PC. Install and start it from its own repo first.

```powershell
curl.exe -s http://127.0.0.1:8000/v1/models
```

- **Check:** the JSON lists `claude_opus`, the default model. The other aliases the app offers are in `config/webapp_config.sample.json`.
- **If it fails:** no output means the hub is not running, so start it. If the list has no `claude_opus`, set up that model in the hub, or pick another vision model in the app's Settings after step 5.

## 4. Start the app

```powershell
.\tray.bat
```

A tray icon appears and keeps the webapp running on port 8444. On a PC without the `fleet-config` repo the script prints `NOTE: shared tray helper not found` and starts the tray anyway.

- **Check:** `curl.exe -s http://127.0.0.1:8444/healthz` prints a line of JSON with `"ok":true`. The first start can take a few seconds.
- **If it fails:** read `webapp\watchdog.log`. To see the server's own error, quit the tray and run `.\scripts\webapp.bat`, which stays in the foreground. If another program holds port 8444, set `webapp.port` in `config/config.json` ([README, Configuration](../README.md#configuration)).

## 5. Open the app

```powershell
Start-Process http://127.0.0.1:8444
```

- **Check:** the page shows the Capture and History tabs.
- **If it fails:** run the check of step 4 again; the page is served by that process.

## 6. Read a first photo

Replace `<path-to-a-photo>` with any photo or screenshot that has text in it.

```powershell
.\.venv\Scripts\python.exe scripts/launcher.py extract <path-to-a-photo>
```

- **Check:** the photo's text prints after the log lines and `$LASTEXITCODE` is `0`.
- **If it fails:** a hub connection or model error sends you back to step 3. An image error means the file is not a readable photo, so try another.

## 7. Optional: set a sign-in password (human)

Without steps 7 and 8 the sign-in gate is off, and any device that can reach port 8444 can use the app. Once the app runs, Settings › Security › Password does both steps: it stores the password and, the first time, creates the token. The terminal command below does the password alone; it asks twice and never shows it.

```powershell
.\.venv\Scripts\python.exe -m src.password set
```

- **Check:** `.\.venv\Scripts\python.exe -m src.password status` prints `Password hash stored`.
- **If it fails:** an empty password changes nothing. Run the command again and type one.

## 8. Optional: turn the sign-in gate on (human)

This writes a secret token to `config/webapp_config.json` and prints it, so run it in your own terminal.

```powershell
.\.venv\Scripts\python.exe scripts\gen_token.py
```

Then right-click the tray icon, choose **Restart webapp**, and wait for it to come back.

- **Check:** the run prints `Wrote a new auth_token`. Another device is asked to sign in; this PC is not. Details: [README, bearer-token auth](../README.md#optional-bearer-token-auth--password-gate).
- **If it fails:** `auth_token is already set` means the gate is already on; `--force` makes a new token and signs every device out.

## 9. Optional: sign in to Tailscale and enable HTTPS (human)

For phone access, install [Tailscale](https://tailscale.com/download) on this PC and the phone and sign both into the same tailnet. In the Tailscale admin console, under DNS, enable **HTTPS Certificates** (once per tailnet).

```powershell
tailscale status
```

- **Check:** the list shows this PC and the phone.
- **If it fails:** `tailscale` not found or logged out: install it or sign in, then run the command again.

## 10. Optional: create the HTTPS certificate (human)

```powershell
.\.venv\Scripts\python.exe scripts\gen_tailscale_cert.py
```

This writes a Let's Encrypt certificate for this PC's tailnet name into `webapp/certificates/`. Devices on the tailnet already trust it, so the phone needs no certificate profile or trust switch.

- **Check:** the run prints `[OK] cert.pem` and `[OK] key.pem`.
- **If it fails:** `tailscale cert failed` means HTTPS Certificates is not enabled (step 9). A timeout means the Tailscale service is not responding.

## 11. Optional: open the firewall (human)

Run this in an administrator PowerShell.

```powershell
# term-app-exempt: the label of the firewall rule
New-NetFirewallRule -DisplayName "photo-ocr 8444" -Direction Inbound -Protocol TCP -LocalPort 8444 -Action Allow -Profile Private
```

- **Check:** the command prints the new rule with `Enabled : True`.
- **If it fails:** `Access is denied` means the terminal is not an administrator one.

## 12. Optional: restart on HTTPS

Right-click the tray icon, choose **Quit**, then start it again.

```powershell
.\tray.bat
```

- **Check:** `curl.exe -sk https://127.0.0.1:8444/healthz` prints a line of JSON with `"ok":true`. From now on this PC uses `https://` too, and the browser warns on `localhost` or `127.0.0.1` because the certificate names the tailnet address.
- **If it fails:** if only `http://` answers, the certificate files are missing, so repeat step 10 and restart again.

## 13. Optional: open it on the phone (human)

```powershell
"https://" + (tailscale status --json | ConvertFrom-Json).Self.DNSName.TrimEnd('.') + ":8444"
```

Open the printed address on the phone, then use **Add to Home Screen** to install the app.

- **Check:** the page loads with no certificate warning and, if the gate is on, accepts the password from step 7.
- **If it fails:** check that Tailscale is connected on the phone, then the firewall rule from step 11.

## Next

- How the app works behind the screens: [quick-reference.md](quick-reference.md).
- A public address through a Cloudflare tunnel: [README, named tunnel](../README.md#persistent-url-via-named-cloudflare-tunnel).
- iPhone problems: [iphone-debugging.md](iphone-debugging.md). Sharing images into the app on Android: [share-target.md](share-target.md).

## For an agent

Work the steps in order and run each success check before the next step. Steps 1 to 6 are yours; ask the owner for the photo in step 6. Stop and ask the owner at every step marked **human**: steps 7 and 8 (sign-in password and token), steps 9, 10, 11 and 13 (Tailscale account, certificate, administrator firewall rule, phone). Step 12 follows step 10. The app has no `.env` file; its secrets are the ones steps 7 and 8 write, plus the optional Telegram alert keys in `config/webapp_config.json`, which only the owner fills in. Never invent a secret, never print one, and never delete a file to get past a failed step.
