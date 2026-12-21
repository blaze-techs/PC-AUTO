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

## What you get

| Artifact | What it does |
|---|---|
| `dist/windows/PCAuto.exe` | Desktop app: overlay HUD, agent, relay server, pairing code, browser console |
| `dist/windows/VirtualController.exe` | Isolated input injection service: mouse, keyboard and virtual gamepad (JSON-lines socket, token auth) |
| `dist/windows/TinyTask.exe` | Macro recorder/player for `.pcascript` files (`record`, `run`, `show`, `convert`) |
| `dist/PC-Auto.apk` | Android remote: live screen preview, phone microphone, prompt box, file upload, task monitor |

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
on your phone, enter `192.168.1.20:8765` and the 6-digit code, then press
**Connect**. You now see the desktop live and can talk to it.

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

## Build from source

```bash
# Python tests
pip install -r requirements.txt
python -m pytest -q

# Windows executables (Linux/macOS via Wine+Docker, or native Windows)
./scripts/build_exe.sh                     # -> dist/windows/*.exe
powershell -File scripts\build_exe.ps1     # native Windows

# Android APK (SDK build-tools only, no Gradle, no network)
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
