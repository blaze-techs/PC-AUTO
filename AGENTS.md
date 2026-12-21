# AGENTS.md

Repository memory for future sessions. Keep it short and factual.

## What this repo is

PC Auto: a self-hosted "computer use" stack — desktop app + agent engine +
relay server (Python) and an Android remote (framework-only Java). Ships three
Windows executables and one APK.

## Layout

```
pcauto/core/     actions, capture, executor, safety, gamepad, agent, llm, asr, video, script, hud
pcauto/server/   FastAPI app, connection hub, browser console
pcauto/desktop/  main.py (PCAuto), vcontroller.py, tinytask.py
pcauto/remote/   anydesk.py (full remote desktop handoff)
pcauto/cli.py    `pcauto` command line (serve/prompt/script/doctor/pair/devices)
android/         plain Java app, no Gradle (Screen tab + Gamepad tab)
examples/        gamepad.pcascript, jumpig.vcd (a real Virtual Controller profile)
packaging/       PyInstaller specs + requirements-win.txt
scripts/         build_apk.sh (aapt2 only), build_exe.sh (Wine), build_exe.ps1
docs/            ARCHITECTURE, PROTOCOL, SECURITY, ANDROID, REPLICA-NOTES
tests/           pytest, 55 tests, no real input injection
```

## Commands

```bash
python -m pytest -q                    # tests (Linux, no GUI needed)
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

## Status / next steps

* Working: agent loop, offline planner, safety gate, scripts, video planning,
  pairing, phone remote, HUD, virtual gamepad (`.vcd` import, APK Gamepad tab),
  AnyDesk handoff, both build pipelines.
* Not done: on-device ASR (uses PC-side faster-whisper or OpenAI API), WebRTC
  transport (JPEG-over-WebSocket today), code-signed installers, Play Store
  packaging.
