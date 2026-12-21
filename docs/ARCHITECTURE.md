# Architecture

PC Auto is four cooperating pieces. Each one can run alone, which is what makes
the system debuggable and testable on a headless CI box.

```
pcauto/
├── core/         engine: actions, capture, executor, safety, agent, LLM, ASR, video, script, HUD
├── server/       FastAPI app + connection hub + browser console
├── desktop/      three Windows entry points: main (PCAuto), vcontroller, tinytask
└── cli.py        `pcauto` command line
```

## 1. The action model is the contract

Everything funnels through `pcauto/core/actions.py`:

```python
Action("click", {"x": 120, "y": 480, "button": "left", "clicks": 1})
```

* the **model** returns these as JSON,
* the **script** parser produces them from text,
* the **video** planner produces them from frames,
* the **phone** produces them from taps,
* the **executor** is the only component allowed to perform them.

One schema means one validator, one safety classifier and one audit trail.

## 2. The loop (why it feels fast)

`Agent._run_goal` is deliberately small:

```
frame = capture.grab()                 # ~2 ms with mss
reply = llm.decide(frame, goal, ...)   # one vision call
for action in reply.actions: execute() # immediate
repeat
```

Skydive's headline claim is speed from *continuous* streaming instead of
screenshot-per-step. PC Auto does the same two things:

* `FrameStream` grabs the desktop continuously in its own thread and pushes
  JPEG frames to every connected remote. Identical frames are dropped using a
  32×18 perceptual hash, and quality is fixed per session so the encoder stays
  cheap.
* The model receives a **downscaled** copy (default 1280 px wide) on demand, so
  upload size stays small while the human still sees a sharp stream.

The frame stream never blocks on the model, so the phone keeps showing live
video while the model is thinking.

## 3. Input injection: `VirtualController.exe`

`PCAuto.exe` can drive the mouse itself, but the design keeps an isolated
injector available:

* it owns button state, so a crash in the network-facing process cannot leave a
  mouse button stuck down (`release_all()` runs on shutdown),
* it exposes a token-authenticated JSON-lines socket on `127.0.0.1:47801`, so any
  local tool — CI job, another app, a test harness — can drive input,
* it can run at a different privilege level from the agent.

```
$ VirtualController.exe --port 47801
VirtualController 1.0.0 on 127.0.0.1:47801 (backend=windows, token=C:\Users\me\.pcauto\vcontroller.token)

$ echo '{"op":"click","x":100,"y":200,"token":"..."}' | nc 127.0.0.1 47801
{"ok": true, "result": "clicked left at 100,200"}
```

Under the hood it uses `SendInput` through ctypes (`pcauto/core/win_backend.py`):
absolute virtual-desktop coordinates for the cursor, interpolated movement for a
human-looking glide, `KEYEVENTF_UNICODE` for text so any layout works, and
`GetLastInputInfo` so the agent can tell when you are using the machine.

## 4. Macros: `TinyTask.exe`

The classic TinyTask idea — record, save, replay — kept intentionally small:

```
record  → pynput hooks → Recorder → .pcascript (JSON)
run     → Script.load → Executor (same safety gate) → done
convert → text DSL → JSON
show    → pretty-print
```

Because scripts are plain data, the same file can be produced by a human, by the
recorder, or by the video planner, and it can be replayed on another machine.

## 5. Safety gate

`pcauto/core/safety.py` classifies every action before it runs:

| Tier | Examples | Behaviour |
|---|---|---|
| `blocked` | `format c:`, `rm -rf /`, `curl … \| bash`, `Ctrl+Alt+Del`, registry wipes | refused, reported |
| `confirm` | any shell command, file deletion, installer launch, credential-shaped typing | waits for a human |
| `safe` | clicks, typing, scrolling, waits, annotations | runs |

Approvals are asynchronous: the executor blocks on a `threading.Event` while the
hub broadcasts `approval_request` to the phone, the browser console and the HUD.
Any of them can approve or deny; a timeout denies.

Two more Skydive-inspired behaviours:

* **Human priority** — before acting, the executor checks `idle_seconds()` and
  yields if you are actively moving the mouse.
* **Visible stop** — the HUD always shows STOP; the phone always has STOP; the
  browser always has STOP. `Esc`-style global hotkeys are left to the OS.

## 6. Overlay HUD

`pcauto/core/hud.py` is a click-through, always-on-top Tk window that draws the
model's annotations (`circle`, `rect`, `arrow`, `text`) with a TTL, shows the
current status line, and carries STOP/Pause. Tk is used because it ships with
CPython, so the frozen exe needs no extra runtime.

## 7. Server

`pcauto/server/app.py` exposes:

* `/api/pair` (code → token), `/api/upload`, `/api/command`, `/api/control`,
  `/api/state`, `/api/screenshot.jpg`, `/api/health`, `/api/info`,
* `/ws/remote` (phone and browser): binary JPEG frames out, JSON commands in,
  binary PCM audio in,
* `/` browser console — a third remote for free.

The hub (`server/hub.py`) is the only component that knows about sockets. Agent
threads call `hub.emit()`; the hub marshals onto the asyncio loop with
`run_coroutine_threadsafe`, so no locks are shared with the event loop.

## 8. Phone app

`android/app/src/main/java/dev/pcauto` is plain Java against the framework:

* `WsClient` — a 250-line RFC 6455 client (the framework has none, and this
  avoids AndroidX/OkHttp entirely),
* `Api` — pairing and multipart upload via `HttpURLConnection`,
* `MicStreamer` — `AudioRecord` 16 kHz mono PCM in 100 ms chunks,
* `MainActivity` — programmatic UI: preview, prompt, mic, upload, controls, log.

The PC does the heavy lifting (ASR, vision, planning), so the APK stays 29 KB and
works on Android 7+.
