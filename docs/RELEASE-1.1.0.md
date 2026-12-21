# PC Auto 1.1.0

Control this PC from your phone: watch the screen, talk to it, send it a prompt,
a video or a script, drive the keyboard, mouse and gamepad, use the phone as a
webcam, and power the machine on or off remotely.

## Downloads

| File | What it is |
|---|---|
| `PC-Auto-1.1.0-win-x64.zip` | `PCAuto.exe`, `TinyTask.exe`, `VirtualController.exe` (Windows 10/11 x64, no install needed) |
| `PC-Auto-1.1.0-android.apk` | Android 7.0+ companion app (debug-signed) |
| `manifest.json` | versions, URLs and SHA-256 used by the in-app updaters |

Unzip the Windows bundle into one folder and run `PCAuto.exe`. It prints a
pairing code and a console URL. Install the APK, enter the PC address (or press
**Find PCs**), type the code and connect.

## New in 1.1.0

**Power control**
- Sleep, hibernate, restart, shut down, lock and log off from the phone, the
  browser console or `PCAuto.exe`'s console.
- Shutdown and restart always have a cancel window; every session-ending action
  is `CONFIRM` in the safety guard, and the HTTP API answers `428` unless the
  request carries `confirm`.
- Wake-on-LAN: the phone sends the magic packet itself, so a powered-off PC can
  be switched on without anything running on it. `power` in the console prints
  the MAC addresses to use.
- Wake timers: `power sleep 300` sleeps now and wakes again in five minutes.

**Phone as a webcam**
- Camera tab streams the phone camera to the PC.
- The PC republishes it as MJPEG (`/api/camera/stream.mjpg`) for OBS, VLC or a
  browser, plus single-frame and snapshot endpoints and a `camera record` GIF
  clip in the console.

**Updates that reach installed copies**
- `PCAuto.exe` checks for a newer release at startup and can replace itself from
  the console (`update apply`) after verifying the SHA-256.
- The APK checks on connect, offers the phone and the PC updates, downloads
  through `DownloadManager` and opens the installer. The PC can also push an
  update notice to every connected phone.

**Everything in one console**
- `PCAuto.exe` now opens an interactive console: `pairing`, `status`, `power`,
  `camera`, `update`, `pad`, `remote`, `task`, `script`, `guard`, `qr`, `quit`.
- `--no-console` for unattended runs, `--console` to force it.

**Smaller things**
- UDP discovery beacon plus **Find PCs** in the app, no typing addresses.
- QR pairing images in the terminal and the browser console.
- spacedesk handoff helper alongside the existing AnyDesk one.
- Artifacts are organised under `dist/windows`, `dist/android` and
  `dist/release/<version>`.

## Safety

* Everything runs on your own machines; there is no cloud relay.
* Pairing needs the 6-digit code, and every request carries a token.
* Destructive actions ask first, are logged, and can be cancelled.
* `--guard strict`, `--guard confirm`, `--guard dry` and `--dry-run` are there
  when you want the PC to stay hands-off.

## Notes

* The Windows executables are unsigned, so SmartScreen will warn once: **More
  info → Run anyway**.
* The APK is debug-signed; enable "install unknown apps" for your browser or
  file manager.
* Wake-on-LAN needs "Wake on LAN/PCIe" enabled in the BIOS and the network
  adapter, and a wired or WoWLAN-capable connection.
* A vision model is optional. Without a key PC Auto falls back to the offline
  planner, which executes explicit commands and `.pcascript` files.
