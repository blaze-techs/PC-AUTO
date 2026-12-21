# PC Auto

**Control your Windows PC with your voice, a text prompt, a screen recording, or a script — from the PC itself or from your phone.**

[**Download 1.0.0**](https://github.com/blaze-techs/PC-AUTO/releases/tag/v1.0.0) —
[`PCAuto.exe`](https://github.com/blaze-techs/PC-AUTO/releases/download/v1.0.0/PCAuto.exe) ·
[`PC-Auto.apk`](https://github.com/blaze-techs/PC-AUTO/releases/download/v1.0.0/PC-Auto.apk) ·
[`VirtualController.exe`](https://github.com/blaze-techs/PC-AUTO/releases/download/v1.0.0/VirtualController.exe) ·
[`TinyTask.exe`](https://github.com/blaze-techs/PC-AUTO/releases/download/v1.0.0/TinyTask.exe)

PC Auto is an open, self-hosted implementation of the ideas behind
[OpenAI's Skydive](https://openai.com/index/meet-skydive/): a computer-use agent
that streams your desktop to a model, acts on it at speed, draws on top of your
screen, and lets you take over at any moment. This repository contains the whole
stack — desktop app, agent engine, relay server and Android remote — plus
replicas of the two small Windows helpers the original concept relies on:
`VirtualController.exe` (input injection) and `TinyTask.exe` (macro replay).

```
                       ┌──────────────────────────────────────────────┐
  voice ──┐            │                PCAuto.exe                    │
  text  ──┼── phone ──▶│  ┌───────────┐   ┌──────────┐  ┌──────────┐  │
  video ──┤   (APK)    │  │ relay hub │──▶│  agent   │─▶│ executor │  │
  script ─┘            │  │ WS + REST │   │  loop    │  │ + safety │  │
                       │  └───────────┘   └──────────┘  └────┬─────┘  │
                       │        ▲               ▲            │        │
                       │   JPEG frames     screenshots       ▼        │
                       │        │               │      VirtualController.exe
                       │   ┌────┴───────────────┴────┐  (SendInput)   │
                       │   │ screen capture (mss)    │                │
                       │   └─────────────────────────┘                │
                       │        HUD overlay (annotations, STOP)       │
                       └──────────────────────────────────────────────┘
```

---

**Download 1.2.2:** [Windows bundle](https://github.com/blaze-techs/PC-AUTO/releases/download/v1.2.2/PC-Auto-1.2.2-win-x64.zip) ·
[Android APK](https://github.com/blaze-techs/PC-AUTO/releases/download/v1.2.2/PC-Auto-1.2.2-android.apk) ·
[release notes](https://github.com/blaze-techs/PC-AUTO/releases/tag/v1.2.2)

## What you get

| Artifact | What it does |
|---|---|
| `dist/windows/PCAuto.exe` | Desktop app: overlay HUD, agent, relay server, pairing code, browser console |
| `dist/windows/VirtualController.exe` | Isolated input injection service: mouse, keyboard and virtual gamepad (JSON-lines socket, token auth) |
| `dist/windows/TinyTask.exe` | Macro recorder/player for `.pcascript` files (`record`, `run`, `show`, `convert`) |
| `dist/android/PC-Auto.apk` | Android remote: live screen preview, phone microphone and camera, prompt box, AI chat + link tab, file upload, power panel, task monitor, crash log |

Five ways to drive the PC:

1. **Voice** — hold *Mic* in the APK (or talk to the PC's own microphone). Audio is
   streamed as 16 kHz PCM, a VAD splits utterances, speech-to-text turns them into
   commands that join the running conversation.
2. **Text prompt** — type in the APK, the browser console, or the CLI.
3. **Video illustration** — upload a screen recording; PC Auto samples frames,
   reads on-screen text with OCR, and reconstructs an executable step list.
4. **Script** — a `.pcascript` file (JSON or a readable text DSL) runs step by step,
   with the same safety gate and audit log as everything else.
5. **Gamepad** — the APK's Gamepad tab, the browser console, or `pad` script lines
   drive a virtual Xbox 360 pad (ViGEm or vJoy). Existing Virtual Controller
   `.vcd` profiles load unchanged: `pad profile examples/jumpig.vcd`.

Need the full desktop, not a preview? Press **Full remote** and PC Auto starts
AnyDesk, sets an unattended password and shows you the ID to connect to.

### The AI, and how to link it

New in 1.2.2: the pairing decision itself is unit-tested (`AutoLink`), the
client test runs in CI (`scripts/test_android.sh`), and the leftover "link this
phone" wording is gone.

New in 1.2.1: the code `PCAuto.exe` prints is an **admin** credential. Type the
IP and the code in the app and it links itself — every feature (screen, input,
camera, mic, files, gamepad, power, updates, AI) is already available. No second
link step.

New in 1.2.0: PC Auto ships an assistant that can both **chat** and **act** on the
PC. It runs inside `PCAuto.exe`, so the key never leaves your machine and the
phone only ever talks to your PC.

```
phone (AI tab) ──┐
browser console ─┼──▶ PCAuto.exe  /api/ai/chat ──▶ your provider (OpenAI, Ollama, …)
console `ai chat`┘                                   │
                                                     └─ tool calls ──▶ executor + guard
```

**1. Give the PC a brain.** One command, any OpenAI-compatible endpoint:

```
PCAuto> ai key openai sk-...            # or openrouter, groq, anthropic, gemini
PCAuto> ai key ollama                   # local, no key needed (ollama serve)
PCAuto> ai providers                    # what is available, and the docs link
PCAuto> ai test                         # round-trip check, prints the reply
```

The key is written to `~/.pcauto/ai.json` with mode 600, and `ai status` only
ever shows the last four characters. The browser console and the phone can set
the model, but only the PC can set the key.

**2. Decide what it may do.**

```
PCAuto> ai control on      # it can use the mouse and keyboard (default)
PCAuto> ai control off     # chat only, no tools are sent to the model
```

Even with control on, every action goes through the same safety guard as a typed
prompt: in `confirm` mode the PC asks before anything destructive, and
`--guard strict` or `--guard dry` still apply. The model can call these tools:

| Tool | What it does |
|---|---|
| `pc_task` | hands a goal to the computer-use agent (screenshots + mouse/keyboard loop) |
| `open_app`, `type_text`, `press_keys`, `click` | single input actions |
| `run_script` | runs a list of PC Auto actions |
| `power` | sleep, hibernate, shutdown, restart, lock, logoff, cancel — destructive ones need `confirm` and are refused in dry/strict mode |
| `screenshot`, `camera_snapshot`, `pc_status` | look at the screen or the phone camera, report state |

**3. Pairing is one step: the IP and the code are the whole thing.**

The 6-digit code `PCAuto.exe` prints is an **admin** credential. Type the IP and
that code in the app (or the browser console) and everything is already
available — screen, mouse and keyboard, camera, mic, files, gamepad, power,
updates and the AI. There is no second "link" step. The app even links by itself
as soon as both fields are filled in, and remembers them for next time.

Share codes below are only for handing access to *another* phone or a browser.

```
PCAuto> ai link              # open link, no password
PCAuto> ai link hunter2      # password-protected link
PCAuto> ai link hunter2 30   # ... that expires in 30 minutes
```

That prints a 6-character code, a `pcauto://ai?host=…&code=…` deep link and an
ASCII QR. On another phone: **AI tab → Share → Redeem**, type the code (and
password). Or scan the QR with that phone's camera — it opens the app already
linked. A phone paired with the PC's own code never needs this. For a browser,
open the printed `http://<pc>:8765/ai/link?code=…` URL: it asks for the password
and then shows the token.

Links live in `~/.pcauto/links.json` (passwords are PBKDF2 hashes, never plain
text), carry a scope — `control` or `chat` — and can be revoked:

```
PCAuto> ai links             # what exists, how often used
PCAuto> ai revoke xdbj3d
```

A `chat`-scoped link cannot act on the PC even if it asks to; the server strips
the control flag before the model is called.

**4. Talk to it.** Anywhere:

* phone **AI tab** — chat box, tool-call log, **Control** toggle, **Model** picker,
  **Link**, **Clear**;
* browser console → **AI** section — chat, link button with QR, plugin list;
* `PCAuto> ai chat open notepad and type the shopping list`.

**5. Plugins — teach the AI your own devices.** Drop a JSON file in
`~/.pcauto/plugins/` and the AI can call it like any built-in tool:

```json
{"name": "desk_light",
 "description": "Switch the desk light on or off",
 "parameters": {"type": "object", "properties": {"on": {"type": "boolean"}}},
 "type": "http", "method": "POST",
 "url": "http://192.168.1.50/api/light", "body": {"on": "{{on}}"}}
```

`{{name}}` placeholders are filled from the model's arguments. `"type": "command"`
plugins run a local program and are only loaded with `--allow-shell`; they are
refused outright in `dry`/`strict` guard modes. Manage them with
`ai plugins` and `ai plugin desk_light off`, or from the phone's AI status sheet.

**Chat history** is per client (phone, browser, console) and kept in memory; the
phone's **Clear** button starts a fresh conversation.

### Power control

The PC can be driven even when nobody is sitting in front of it:

| Action | Where | Notes |
|---|---|---|
| `sleep` / `hibernate` | console, phone Tools tab, browser | optional wake timer: `power sleep 300` wakes after 5 min |
| `shutdown` / `restart` | console, phone, browser | a cancel window (`delay`, default 15-30 s) always applies |
| `lock` / `logoff` | console, phone, browser | lock keeps the session, logoff ends it |
| `wake` (Wake-on-LAN) | phone (works while the PC is off), console, browser | magic packet from the phone, no agent needed on the PC |
| `cancel` | console, phone, browser | aborts a pending shutdown/restart |

Everything that ends the session is classified `CONFIRM` by the safety guard, so
the phone asks first and the HTTP API returns `428` unless `confirm` is sent.
Wake-on-LAN needs BIOS/UEFI "Wake on PCIe/LAN" plus a NIC setting; `power` in
the console prints the detected MAC addresses to put in your router or the app.

### Phone as a camera

The APK's **Camera** tab streams the phone camera to the PC over the same
WebSocket. The PC republishes it, so any program that accepts a webcam URL sees
the phone:

* `http://<pc>:8765/api/camera/stream.mjpg` — MJPEG for OBS, VLC, Zoom (virtual
  camera), browsers
* `GET /api/camera/frame.jpg` — single frame
* `GET /api/camera/snapshot.jpg` — writes a JPEG to the captures folder
* `camera record` / `camera stop` in the console — saves a GIF clip of what the
  phone saw

### Updates, pushed to installed copies

Both apps update themselves; nobody has to re-download by hand.

* `PCAuto.exe` checks GitHub releases at startup (`--no-update-check` disables
  it), logs a warning, and `update apply` in the console (or **Update this PC**
  in the browser console) downloads the release, verifies its SHA-256 and swaps
  the binary in place.
* The APK checks the PC (`GET /api/update`) when it connects, offers
  **This phone / The PC / Later**, downloads through `DownloadManager` and
  opens the installer. The PC can also push a notice to every connected phone
  (`POST /api/update/push`), which is how you reach users who never reopen the
  update screen.
* `scripts/make_release.py` builds `manifest.json` with version, notes, URLs
  and SHA-256 for both artifacts — that file is what the checks read.

---

## Quick start (Windows)

```powershell
# 1. run the app (no install, no admin rights needed)
.\PCAuto.exe

# it prints something like:
#   Pairing code : 481920
#   Console      : http://192.168.1.20:8765/
```

Open the console URL in any browser on the same network, or install `PC-Auto.apk`
on your phone, enter `192.168.1.20:8765` and the 6-digit code. The app links on
its own the moment the code is complete — no button, no second step. You now see
the desktop live, have admin control over every feature, and can talk to it.

To use a vision model (free-form requests, screen understanding), set a key
before starting — any OpenAI-compatible endpoint works:

```powershell
$env:OPENAI_API_KEY   = "sk-..."
$env:PCAUTO_LLM_MODEL = "gpt-4o-mini"          # or llama3.2-vision via Ollama
.\PCAuto.exe
```

Without a key PC Auto still works: it falls back to an **offline planner** that
executes explicit commands (`open notepad`, `type hello`, `press ctrl+s`,
`click 120 480`, `wait 2`) and any `.pcascript` you give it.

---

## Using the phone remote

* **Live preview** — the desktop is streamed as JPEG frames over one WebSocket
  (≈12 fps, change-detected, adaptive quality).
* **Tap to click** — tap the preview and PC Auto clicks the matching point on the PC.
* **Mic** — the button streams your voice; the PC transcribes and acts.
* **Upload** — send a `.pcascript`, a `.txt` prompt, or a video (`.mp4`, `.mov`,
  `.webm`…). Video is converted into a step list on the PC.
* **Monitor** — the log shows every step, the task banner shows the current goal
  and state, and risky actions pop an approve/deny dialog.
* **Stop / Pause / Take over** — always one tap away.
* **Gamepad tab** — A/B/X/Y, LB/RB, Back/Start, hat and two analog sticks, plus
  `.vcd` profile upload; it drives a virtual Xbox 360 pad on the PC.
* **Camera tab** — send the phone camera to the PC as a webcam, flip front/back,
  stop and restart without dropping the session.
* **Tools tab** — power (sleep, hibernate, lock, log off, restart, shut down,
  cancel, wake-on-LAN), find PCs on the network, check and apply updates for
  both apps, and open the spacedesk or AnyDesk handoff.
* **Full remote** — hands off to AnyDesk for a complete desktop session with
  audio, clipboard and file transfer.

---

## Scripts: `.pcascript`

Text DSL (hand-editable):

```
# save a note
open notepad
wait 0.8
type "hello from PC Auto"
key ctrl+s
wait 0.5
type "note.txt"
key enter
```

or JSON, which is what the recorder and the video planner emit:

```json
{"name": "save note", "loop": 1, "speed": 1.0,
 "steps": [{"type": "open", "target": "notepad"},
           {"type": "wait", "seconds": 0.8},
           {"type": "type", "text": "hello"},
           {"type": "key", "keys": "ctrl+s"}]}
```

```powershell
TinyTask.exe run demo.pcascript --speed 2
TinyTask.exe record mymacro.pcascript --seconds 30
TinyTask.exe show demo.pcascript
```

---

## Command line

```powershell
PCAuto.exe --prompt "open notepad and type status report" --headless
PCAuto.exe --script demo.pcascript --guard strict
PCAuto.exe --dry-run                     # never touches mouse/keyboard
python -m pcauto.cli doctor              # environment check
python -m pcauto.cli pair 481920 --host 192.168.1.20
python -m pcauto.cli devices --revoke <token>
```

Safety modes (`--guard`):

| Mode | Behaviour |
|---|---|
| `auto` | safe actions run, "confirm" actions auto-approved |
| `confirm` *(default)* | destructive/irreversible actions wait for a human |
| `strict` | every action needs approval |
| `dry` | nothing is executed, everything is logged |

Blocked outright: disk formatting, `rm -rf /`, registry wipes, shutdown,
`curl | bash`, credential-shaped typing, `Ctrl+Alt+Del`, and similar.

---

## Console commands

`PCAuto.exe` opens an interactive console (also when double-clicked from
Explorer). Type `help`:

```
pairing     code, qr, devices                 show / rotate pairing info
status      info tasks log clear             what the PC and agent are doing
power       sleep|hibernate|shutdown|restart|lock|logoff|cancel|wol|wake
            power sleep 300                  sleep and wake again in 5 min
            power wake aa:bb:cc:dd:ee:ff     magic packet to any PC
camera      status|shot|record|stop          phone camera as a PC video source
update      check|apply|apk|push             self-update the exe, push the apk
pad         press a|release a|stick left 0.5 -1|reset|profile <file.vcd>
remote      anydesk|spacedesk [start|stop|open]
task        <prompt>                         run a task now
script      <file.pcascript>                 run a script file
guard       auto|confirm|strict|dry          change the safety mode
stop        pause|resume|takeover            control the running task
qr                                           print the pairing QR in the terminal
quit        exit                             stop PC Auto
```

`--no-console` starts without it (useful for a service), `--console` forces it
even when stdin is not a terminal.

---

## Artifacts

```
dist/
  windows/    PCAuto.exe  VirtualController.exe  TinyTask.exe
  android/    PC-Auto.apk
  release/<version>/
              manifest.json                  versions, URLs, SHA-256
              PC-Auto-<version>-win-x64.zip   the three exes, zipped
              PC-Auto-<version>-android.apk   phone app
```

`python scripts/make_release.py` fills `release/<version>/` from whatever is in
`dist/windows` and `dist/android`, then:

```bash
gh release create v1.1.0 dist/release/1.1.0/* --title "PC Auto 1.1.0" --notes "..."
```

---

## Build from source

```bash
# Python tests
pip install -r requirements.txt
python -m pytest -q

# Windows executables (Linux/macOS via Wine+Docker, or native Windows)
./scripts/build_exe.sh                     # -> dist/windows/*.exe
powershell -File scripts\build_exe.ps1     # native Windows

# Android APK (SDK build-tools only, no Gradle, no network) -> dist/android/PC-Auto.apk
export ANDROID_SDK_ROOT=$HOME/toolchain/sdk JAVA_HOME=$HOME/toolchain/jdk17
./scripts/build_apk.sh                     # -> dist/PC-Auto.apk
```

GitHub Actions (`.github/workflows/build.yml`) builds both artifacts on every
tag and attaches them to the release.

---

## Documentation

* [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md) — how the pieces fit, and how
  `tinytask.exe` / `VirtualController.exe` work
* [`docs/REPLICA-NOTES.md`](docs/REPLICA-NOTES.md) — what AnyDesk, TinyTask and
  Virtual Controller actually do, and the decoded `.vcd` profile format
* [`docs/PROTOCOL.md`](docs/PROTOCOL.md) — WebSocket/HTTP wire protocol
* [`docs/SECURITY.md`](docs/SECURITY.md) — threat model, pairing, hardening
* [`docs/ANDROID.md`](docs/ANDROID.md) — phone app notes and building

## Status

Working prototype: the agent loop, streaming, safety gate, scripts, video
planning, phone remote and both build pipelines are implemented and tested
(55 unit/integration tests). Model quality depends on the vision model you plug
in; without one, use explicit commands and scripts.

## Licence

MIT. PC Auto is an independent project; it is not affiliated with OpenAI and
does not contain any OpenAI code. "Skydive" is referenced only to describe the
design this project reimplements.
