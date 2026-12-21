# PC Auto 1.2.1 — one code, admin access, automatic linking

**The short version:** type the IP address and the 6-digit code that
`PCAuto.exe` prints. That is the whole setup. The app links itself the moment the
last digit lands, and that single code already has admin control over every
feature on the PC. No second link step, no share code, no extra tab.

## What changed

### One code is admin

`POST /api/pair` now returns:

```json
{
  "token": "…",
  "scope": "admin",
  "admin": true,
  "caps": ["screen", "input", "files", "camera", "mic", "power", "gamepad",
           "ai", "ai_control", "plugins", "update", "remote", "devices"],
  "ai": {"linked": true, "control": true}
}
```

On the server, an `admin` token satisfies every scope check (`hub.auth`). The old
`remote` scope still works as an alias, so previously paired phones keep working
after the upgrade.

`GET /api/ai` now also reports `scope`, `admin`, `can_control` and
`needs_link: false`, which is how the app knows it has nothing left to link.

### The app links by itself

* Both fields have a `TextWatcher`. When the address is filled and the code has
  six characters, the app waits 700 ms (so typing is not interrupted), then
  pairs and opens the websocket.
* **Connect** is still there for re-connecting or after editing the address.
* The pairing code is stored next to the token. On launch the app reconnects
  with the token; if the token was revoked on the PC, it pairs again with the
  saved code.
* The header reads `connected (admin)` and the log says
  `linked to 192.168.1.20:8765 - admin access to 13 features`.

### Nothing in the app asks for a second credential

Every tab — preview, input, mic, upload, camera, gamepad, power, update, AI —
uses the pairing token. `MainActivity.aiToken()` prefers the pairing token and
only falls back to a link token, so a narrow `chat` link token can never
downgrade a paired phone.

The AI tab's **Link** button is now **Share**. It creates a link code (optionally
password-protected, optionally expiring) for *another* phone or a browser. It is
never needed for the phone that is already paired.

### Fixes

* `AIConfig.set_provider` keeps the configured endpoint and model when the
  provider preset defines none (`custom`, `ollama`). Switching to `custom` used
  to wipe the base URL, which made `ai key custom <key>` report
  "no AI provider configured".
* `ai provider custom <base-url> [model]` sets the endpoint in the same command.
* `tests/test_console_ai.py` no longer writes into the real `~/.pcauto`.

## Upgrade

1. Replace `PCAuto.exe` (and the two side tools if you use them) with the 1.2.1
   build. The pairing code stays the same unless you rotate it.
2. Install `PC-Auto-1.2.1-android.apk` over the old one (versionCode 4).
3. Enter the IP and the code once. That is it.

Previously paired phones keep their token — it was issued as `remote`, which is
treated exactly like `admin`.

## Verification

* `151 passed` (`pytest`), including the new `tests/test_admin_access.py`:
  pairing returns admin + 13 capabilities, an admin token reaches every feature
  endpoint, a `chat`-scoped link token still cannot control the PC, and
  `/api/ai` reports `needs_link: false`.
* The app's real `Api.java` + `WsClient.java` were compiled and driven against a
  live `pcauto serve --dry-run` server: 33/33 checks passed, including
  `pair grants admin`, `ai status needs no link`, `chat works with the pairing
  token`, every feature endpoint answering the pairing token, and a clean
  websocket close/reconnect.
