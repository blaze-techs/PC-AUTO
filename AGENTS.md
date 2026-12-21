# AGENTS.md

Repository memory for future sessions. Keep it short and factual.

## What this repo is

PC Auto: a self-hosted "computer use" stack — desktop app + agent engine +
relay server (Python) and an Android remote (framework-only Java). Ships three
Windows executables and one APK.

## Layout

```
pcauto/core/     actions, capture, executor, safety, agent, llm, asr, video, script, hud, backends
pcauto/server/   FastAPI app, connection hub, browser console
pcauto/desktop/  main.py (PCAuto), vcontroller.py, tinytask.py
pcauto/cli.py    `pcauto` command line (serve/prompt/script/doctor/pair/devices)
android/         plain Java app, no Gradle
packaging/       PyInstaller specs + requirements-win.txt
scripts/         build_apk.sh (aapt2 only), build_exe.sh (Wine), build_exe.ps1
tests/           pytest, 39 tests, no real input injection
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

* `PyInstaller 6.x` dies under Wine (`isolated` subprocess IPC). The Wine build
  pins `pyinstaller==4.10` + Python 3.10; `packaging/requirements-win.txt` keeps
  `pydantic<2` because pydantic-core needs `bcryptprimitives.dll`, missing in
  Wine 5. Native Windows CI uses Python 3.11 and the same spec files.
* PyInstaller 4.10 does not pick up `pydantic.dataclasses`; the spec adds
  `collect_submodules("pydantic")`.
* Wine needs stdout to be a pipe: `wine app.exe 2>&1 | cat`, not `> file`
  ("can't initialize sys standard streams").
* `SPECPATH` inside a spec is a **directory**, not the spec file path.
* Screen capture cannot work under Wine without an X display; the frame stream
  logs a throttled warning and keeps serving.

## Status / next steps

* Working: agent loop, offline planner, safety gate, scripts, video planning,
  pairing, phone remote, HUD, both build pipelines.
* Not done: on-device ASR (uses PC-side faster-whisper or OpenAI API), WebRTC
  transport (JPEG-over-WebSocket today), code-signed installers, Play Store
  packaging.
