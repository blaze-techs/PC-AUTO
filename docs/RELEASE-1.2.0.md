# PC Auto 1.2.0 — the AI update, and the crash fix

Released 2026-12-21.

## The phone app no longer crashes

The Android app stopped working a moment after it received a command. Three
separate faults lined up, all of them now fixed:

1. **Frames were decoded on the reader thread.** Every incoming JPEG was decoded
   inside the WebSocket reader, so a single slow frame blocked the socket and the
   app was killed. Decoding now happens on its own worker thread, and only the
   newest frame is kept — older ones are dropped instead of piling up in memory.
2. **UI was touched from background threads.** Status text, log lines and the
   progress bar were written straight from the socket thread, which Android
   forbids. Every update now goes through the UI thread.
3. **Closing the socket crashed the reader.** A null check was missing on the
   close path, so the reader thread died with a `NullPointerException` — taking
   the process with it. The client was rewritten (fragmented messages, proper
   close handshake, per-connection state) and the whole message loop is wrapped
   so an unexpected message can no longer kill the app.

Also on the client side: the `onOpen` callback was never called, so the app never
showed *connected*, never checked for updates and never refreshed the AI status.
That is fixed too. Any crash that still happens is written to a log you can read
and send from the phone: **Tools → Crash log**.

On the server, frames are now dropped rather than queued when a client is slow,
so a lagging phone can no longer grow the PC's memory.

## The AI can now drive the PC

`PCAuto.exe` hosts an assistant that chats **and** acts. It speaks to any
OpenAI-compatible endpoint, so OpenAI, OpenRouter, Groq, Anthropic, Gemini,
Ollama and LM Studio all work:

```
PCAuto> ai key openai sk-...
PCAuto> ai test
PCAuto> ai chat open notepad and type the shopping list
```

Tools the model can call: `pc_task` (full computer-use loop), `open_app`,
`type_text`, `press_keys`, `click`, `run_script`, `power`, `screenshot`,
`camera_snapshot`, `pc_status`. Every call passes the same safety guard as a
typed prompt; `ai control off` removes the tools entirely, and destructive power
actions are refused in `dry`/`strict` mode.

## Linking: code, QR, password, plugins

* `ai link`, `ai link <password>`, `ai link <password> <minutes>` — prints a
  6-character code, a `pcauto://ai` deep link and a terminal QR.
* Phone: **AI tab → Link**, or scan the QR with the camera to open the app
  already linked.
* Browser: the printed `http://<pc>:8765/ai/link?code=…` page asks for the
  password before it hands out a token.
* Links are scoped (`control` or `chat`), can expire, can be revoked
  (`ai links`, `ai revoke <code>`) and store only PBKDF2 password hashes.
* **Plugins**: JSON files in `~/.pcauto/plugins/` add your own HTTP or command
  tools, with `{{placeholder}}` arguments. `ai plugins`, `ai plugin <name> off`.

## Chat in both apps

* **Phone** — new **AI** tab: transcript, tool-call log, **Control** toggle,
  **Model** picker, **Link**, **Clear**. It also shows why nothing works yet
  ("the PC has no AI key").
* **Browser console** — new **AI** section: chat, link button with QR, plugin
  list.
* **Console** — `ai chat <text>`.

## Everything else in this release

* `--allow-shell` for command plugins; `ai.json` written with mode 600 and the
  key only ever shown as a hint.
* `GET /api/ai`, `POST /api/ai/config`, `POST /api/ai/test`, `POST /api/ai/chat`,
  `POST /api/ai/reset`, `POST /api/ai/link`, `GET /api/ai/links`,
  `DELETE /api/ai/link/{code}`, `POST /api/ai/redeem`, `GET /ai/link`,
  `GET /api/ai/plugins`, `POST /api/ai/plugins/{name}`.
* The APK build now takes its version from the manifest instead of hardcoding it.
* 130 Python tests pass, including 33 new ones that run against a fake provider;
  a JVM harness exercises the app's real `Api`/`WsClient` code against a live
  server (pairing, AI status, link, redeem, chat, reconnect, clean close).

## Upgrading

Both apps update themselves: `update apply` on the PC, or **This phone** on the
APK. The AI key and links live in `~/.pcauto/` and survive the update.
