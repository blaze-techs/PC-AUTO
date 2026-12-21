# AGENTS.md

Repository memory for future sessions. Keep it short and factual.

## What this repo is

PC Auto: a self-hosted "computer use" stack — desktop app + agent engine +
relay server (Python) and an Android remote (framework-only Java). Ships three
Windows executables and one APK.

## Layout

```
pcauto/core/     actions, capture, executor, safety, gamepad, agent, llm, asr, video, script,
                 hud, power, camera, update, qr, ai, plugins, links
pcauto/server/   FastAPI app, connection hub, browser console, discovery (UDP beacon)
pcauto/desktop/  main.py (PCAuto), console.py (interactive REPL), vcontroller.py, tinytask.py
pcauto/remote/   anydesk.py, spacedesk.py (full remote desktop handoffs)
pcauto/cli.py    `pcauto` command line (serve/prompt/script/doctor/pair/devices)
android/         plain Java app, no Gradle (Screen, Gamepad, Camera, Tools, AI tabs)
examples/        gamepad.pcascript, jumpig.vcd (a real Virtual Controller profile)
packaging/       PyInstaller specs + requirements-win.txt
scripts/         build_apk.sh (aapt2 only), build_exe.sh (Wine), build_exe.ps1,
                 make_release.py (zip + manifest.json + sha256)
docs/            ARCHITECTURE, PROTOCOL, SECURITY, ANDROID, REPLICA-NOTES
tests/           pytest, 130 tests, no real input injection
dist/            windows/ (three exes), android/ (APK), release/<ver>/ (manifest + zip)
```

## Commands

```bash
python -m pytest -q                    # tests (Linux, no GUI needed)
python scripts/make_release.py         # dist/release/<version>/ + manifest.json
python -m pcauto.cli serve --dry-run   # local server, nothing executed
python -m pcauto.cli doctor            # environment report
./scripts/build_apk.sh                 # needs ANDROID_SDK_ROOT + JAVA_HOME
./scripts/build_exe.sh                 # needs Docker; caches under build/wine/
```

## Conventions

* Every capability is an `Action` (`pcauto/core/actions.py`). Never add a code
  path that injects input without going through `Executor`.
* Wire format lives in `pcauto/protocol.py`; the Android client and the browser
  console must be updated together with it (`docs/PROTOCOL.md`).
* Anything destructive must be classified in `pcauto/core/safety.py` and covered
  by a test in `tests/test_safety.py`.
* Keep the Android app free of Gradle/AndroidX: `scripts/build_apk.sh` uses
  aapt2 + javac + d8 + apksigner directly.

## Gotchas (learned the hard way)

* PyInstaller's isolated hook discovery dies under Wine with exit code
  `0x80000000` when a package in the env crashes on import. The culprit here was
  `numpy` (Wine 5 segfaults importing it), so numpy must stay out of
  `packaging/requirements-win.txt`; `pcauto/core/video.py` uses PIL
  `ImageChops` instead. `pydantic<2` stays pinned because pydantic-core needs
  `bcryptprimitives.dll`, missing in Wine 5.
* PyInstaller 4.10 does not pick up `pydantic.dataclasses`; the spec adds
  `collect_submodules("pydantic")`.
* Wine needs stdout to be a pipe: `wine app.exe 2>&1 | cat`, not `> file`
  ("can't initialize sys standard streams").
* `SPECPATH` inside a spec is a **directory**, not the spec file path.
* Screen capture cannot work under Wine without an X display; the frame stream
  logs a throttled warning and keeps serving.
* `Action._coerce` casts `_NUMERIC` keys to `int`, which silently truncates
  `pad_stick.x/y` and `pad_trigger.value`; those types bypass the cast.
* `Action.from_dict` must pop `type` lazily: `data.pop("type", data.pop("action", ...))`
  evaluates the default eagerly and eats an `action` parameter.
* Virtual Controller `.vcd` hat bindings encode direction in `Output.Modifier`
  (2=up, 3=down, 4=left, 5=right) and repeat each key with a release binding
  (`0xF4`+); import dedupes them.

## 1.1 additions

* Power: `pcauto/core/power.py` (sleep/hibernate/shutdown/restart/lock/logoff,
  cancel, Wake-on-LAN magic packets, wake timers). Destructive actions are
  `CONFIRM` in the guard; `/api/power` returns **428** without `confirm`.
  WS message `power` does the same check.
* Phone camera: the APK streams base64 JPEG (`{"t":"camera"}`) → `PhoneCamera`
  in `pcauto/core/camera.py` → MJPEG at `/api/camera/stream.mjpg`.
* Updates: `pcauto/core/update.py` reads
  `https://github.com/<repo>/releases/latest/download/manifest.json` first (no
  API rate limit) and falls back to the releases API. `make_release.py` writes
  that manifest, so releases must always be cut through it.
* Console: `PCAuto.exe` runs a REPL on stdin when it is a TTY (`--no-console`
  disables, `--console` forces).
* Discovery: UDP 8766, magic `PCAUTO1`; the APK's **Find PCs** scans for it.

## 1.2 additions (AI + APK crash fix)

* `pcauto/core/ai.py` — `AIConfig` (provider presets, key in `~/.pcauto/ai.json`,
  mode 600) and `AISession` (tool-calling loop, per-client history). Speaks
  OpenAI chat/completions and Anthropic messages; stdlib `urllib` only.
* `pcauto/core/plugins.py` — `PluginRegistry`: built-in tools (`pc_task`,
  `open_app`, `type_text`, `press_keys`, `click`, `run_script`, `power`,
  `screenshot`, `camera_snapshot`, `pc_status`) plus user JSON plugins in
  `~/.pcauto/plugins/` (`http` or `command`, `{{arg}}` substitution,
  `command` needs `--allow-shell`).
* `pcauto/core/links.py` — `LinkStore`: 6-char codes, PBKDF2 password hashes,
  scope (`control`/`chat`), expiry, revoke. `/ai/link` is the password page.
* Hub tokens carry a `scope`. `/api/pair` issues `admin`; `admin` and the
  historical `remote` satisfy **every** scope check (`hub.auth`), while an `ai`
  link token only matches its own scope. A `chat`-scoped link token is stripped
  of `control` server-side before the model runs (`_link_allows_control`).
* APK crash causes (all fixed): frames decoded on the WS reader thread; UI
  touched from background threads; NPE on close killed the reader; `onOpen`
  never called. Frames are now coalesced (`pendingFrame`) and decoded on
  `pcauto-frames` at `inSampleSize=2` for >1200px desktops. `App.java` logs
  crashes to `files/crash.log`, readable via Tools → Crash log.
* `Hub.publish_frame` drops a frame while one is in flight
  (`_frame_pending`/`frames_dropped`) so a slow client cannot grow PC memory.
* `scripts/build_apk.sh` no longer hardcodes `--version-code/--version-name`;
  the manifest is the single source (it silently overrode it before).

## 1.2.1 additions (one code = admin, auto-link)

* `/api/pair` now returns `scope: "admin"`, `admin: true`, the capability list
  (`ADMIN_CAPS` in `pcauto/server/app.py`) and `ai: {linked, control}`.
  `GET /api/ai` echoes `scope`, `admin`, `can_control`, `needs_link: false`.
* `MainActivity.aiToken()` prefers the pairing token and only falls back to a
  link token, so a narrow link token can never downgrade a paired phone.
* Auto-link: `TextWatcher`s on the address/code fields call `scheduleAutoLink()`
  (700 ms debounce) and `connect(true)` fires by itself once the code has 6
  characters. The code is stored in prefs so a revoked token re-pairs on launch.
* `AIConfig.set_provider` keeps the existing `base_url`/`model` when the preset
  defines none (`custom`, `ollama`). It used to wipe them, which made
  `ai key custom <key>` look like "no provider configured".
* Tests: `tests/test_admin_access.py` (pair caps, admin superset, chat-scope
  link cannot control, admin can), `tests/test_console_ai.py`.

## Things that must not regress

* The APK signing key is `android/keystore/pcauto-debug.keystore`, committed on
  purpose (alias `androiddebugkey`, password `android`). `build_apk.sh` fails if
  the certificate digest is not `939464fa…5618`; a new key means updates cannot
  install over older builds. Do not "clean up" this file.
* Do not bring back `android-actions/setup-android` — it installs the retired
  `tools` package and fails the `android-apk` job.
* `scripts/make_release.py` must stay self-consistent: `manifest.json` hashes
  are computed from the artifacts in the same directory.

## Testing the app without a device

No `/dev/kvm`, so the APK cannot run in an emulator. `scripts/test_android.sh`
compiles the real `Api.java` + `WsClient.java` + `AutoLink.java` against
`org.json` (downloaded to `build/tools/`) plus a stub `android/util/Base64.java`,
then:

* runs `tests/android/dev/pcauto/AutoLinkTest.java` — the pairing decisions
  (6 digits + address, no token, not already open; re-pair after a revoked
  token) as a plain JVM test, no Android types involved;
* runs `tests/android/ClientHarness.java` against a live
  `python -m pcauto.cli serve --dry-run` plus `tests/android/fake_ai.py` as an
  OpenAI-compatible provider.

That catches protocol/JSON mismatches and reader-thread bugs (it is how the
missing `onOpen` callback was found). The `android-client` CI job runs it on
every push. Keep `AutoLink` free of `android.*` imports or the JVM test stops
compiling.

## Status / next steps

* Working: agent loop, offline planner, safety gate, scripts, video planning,
  pairing, phone remote, HUD, virtual gamepad (`.vcd` import, APK Gamepad tab),
  AnyDesk handoff, both build pipelines.
* AI: chat + tool control, linking (code/QR/password), plugins, chat in the APK,
  browser console and REPL.
* Not done: on-device ASR (uses PC-side faster-whisper or OpenAI API), WebRTC
  transport (JPEG-over-WebSocket today), code-signed installers, Play Store
  packaging. spacedesk is detected/launched but its driver is not bundled
  (licence); RemoteMouse's QR/tray/input ideas are replicated natively instead
  of shipping their binary.
