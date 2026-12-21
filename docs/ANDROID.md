# Android remote

`PC-Auto.apk` is 29 KB, targets Android 14 (API 34) and runs on Android 7 (API 24)
and newer. It has no third-party dependencies: no AndroidX, no OkHttp, no Gradle.

## What it does

| Control | Behaviour |
|---|---|
| address + code | pairs (`POST /api/pair`) and opens `/ws/remote` **by itself** once the code is complete — no button press, no second link step |
| **Connect** | still there, for re-connecting or after editing the address |
| preview | live JPEG frames; tap to click that point on the PC |
| **Send** | sends the typed prompt |
| **Mic** | streams 16 kHz PCM to the PC, which transcribes it |
| **Upload** | picks any file; scripts and videos are executed, text becomes a prompt |
| **Snapshot** | asks the PC to annotate its own screen |
| **Pause / Take over / STOP** | task control |
| **Approve / Deny** | answers the approval dialog, also shown as a popup |
| log pane | every step, warning and error, colour coded |
| **AI** tab | chat with the PC's AI, tool-call log, **Control** on/off, **Model**, **Share**, **Clear** |
| **Share** | optional: makes a link code (and password) for *another* phone or a browser |
| **Tools → AI status / Crash log** | what the AI can do, and any crash the app recorded |

## One code, admin everywhere

The 6-digit code from `PCAuto.exe` is an **admin** token: `/api/pair` returns
`scope: "admin"`, `admin: true` and the full capability list (`screen`, `input`,
`files`, `camera`, `mic`, `power`, `gamepad`, `ai`, `ai_control`, `plugins`,
`update`, `remote`, `devices`). Every tab uses that one token, so nothing in the
app asks for a second credential. The header shows `connected (admin)` and the
AI tab shows `ADMIN`.

An admin token satisfies every scope check on the server. Link tokens made with
**Share** (or `ai link`) keep their narrower `control` / `chat` scope and never
override the pairing token: `MainActivity.aiToken()` prefers the admin token and
only falls back to a link token when the phone is not paired.

The token, the address and the code are stored in `SharedPreferences`. On the
next launch the app reconnects with the token; if the token was revoked it pairs
again with the saved code. Revoke from the PC with `pcauto devices --revoke` if
the phone is lost.

## Linking with a QR code

`ai link` on the PC prints `pcauto://ai?host=…&port=…&code=…`. The app registers
that scheme, so scanning the QR with the phone camera opens PC Auto with the
address filled in and the link redeemed automatically (a password-protected link
opens the password prompt first).

## When it crashes

`App.java` installs an uncaught-exception handler and writes the stack trace to
`files/crash.log` inside the app sandbox. **Tools → Crash log** shows it, with
**Send** (share sheet) and **Clear**.

## Testing without a device

```bash
JAVA_HOME=$HOME/toolchain/jdk17 ./scripts/test_android.sh
```

Compiles the app's real `Api`/`WsClient`/`AutoLink` and runs the pairing
decisions plus a full protocol round trip against a live dry-run server.

## Signing

Every build signs with `android/keystore/pcauto-debug.keystore` (alias
`androiddebugkey`, password `android`). It is committed on purpose: Android only
installs an update over an existing app when the signing certificate matches, so
one shared key keeps `PCAuto.exe`'s updater and a manual APK install working.
The key protects nothing — it is a self-signed debug cert — and
`scripts/build_apk.sh` fails the build if the certificate digest ever changes
(`939464fa…5618`).

## Building

```bash
export ANDROID_SDK_ROOT=$HOME/toolchain/sdk   # platforms;android-34 + build-tools;34.0.0
export JAVA_HOME=$HOME/toolchain/jdk17
./scripts/build_apk.sh
# -> dist/PC-Auto.apk (signed with ~/.pcauto/android-debug.keystore)
```

The script runs `aapt2 compile`, `aapt2 link`, `javac`, `d8`, `zipalign` and
`apksigner` directly. That keeps CI simple and the build reproducible without a
Gradle daemon or network access.

### Release signing

```bash
export PCAUTO_KEYSTORE=/path/to/release.keystore
# then edit scripts/build_apk.sh to pass --ks-pass/--key-pass for your key
```

## Notes and limits

* Cleartext HTTP is allowed (`usesCleartextTraffic="true"`) for LAN use. For
  anything beyond your home network, put the PC behind WireGuard/Tailscale.
* No on-device speech recognition: audio is streamed, so the PC needs either
  `faster-whisper` (`pip install faster-whisper`) or an OpenAI key.
* The preview is JPEG over WebSocket, not WebRTC. It is ~1-3 Mbit/s at 12 fps and
  adapts by dropping unchanged frames.
