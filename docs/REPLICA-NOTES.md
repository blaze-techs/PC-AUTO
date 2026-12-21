# Replica notes: what the three supplied binaries do

Analysis of the files supplied as references, and how PC Auto maps onto each.
Everything below comes from static inspection (PE headers, imports, version
resources, bundled profiles and release notes). The binaries were never
executed.

| File | SHA-256 | Identity |
|---|---|---|
| `anydesk.zip` | `fb06574993a588c1761f63557899b50e2d440205c2777de8debf876f36fb0a2a` | AnyDesk 9.8.3 (AnyDesk Software GmbH), `AnyDesk.exe` 8.4 MB + `gcapi.dll` |
| `tinytask.exe` | `75e06ac5b7c1adb01ab994633466685e3dcef31d635eba1734fe16c7893ffe12` | TinyTask 1.77, 35 KB packed Win32 macro recorder |
| `virtualcontroller.zip` | `a900213274ee220ccba601c46a3f858cb51edc5b419838a2516d2d00c2376ae3` | Virtual Controller 1.0.7.2 (.NET, keyboard/mouse to virtual gamepad) |

## 1. AnyDesk 9.8.3 - the remote transport

A commercial remote desktop client. Nothing here needs to be cloned: PC Auto
drives it instead.

* `AnyDesk.exe` is a 32-bit PE built 2026-10-19, signed by AnyDesk Software GmbH.
* It provides the full interactive session (audio, clipboard, file transfer,
  multi-monitor, NAT traversal through AnyDesk's relay).

What PC Auto does with it (`pcauto/remote/anydesk.py`):

```
GET  /api/remote/anydesk          -> {installed, id, version, running}
POST /api/remote/anydesk {action} -> starts AnyDesk, sets an unattended
                                     password, returns {id, password, ready}
```

The phone and the browser console show the ID and password behind a "Full
remote" button. Use the PC Auto preview for agent work, AnyDesk when a human
needs the real desktop. `PCAUTO_ANYDESK=/path/to/AnyDesk.exe` overrides
detection.

## 2. TinyTask 1.77 - the macro recorder

A 35 KB x86 Win32 program. Imports are only `KERNEL32`, `USER32`, `GDI32`,
`SHELL32`, `comdlg32` - no networking, no .NET, no child-process spawning. The
`.text` section is packed, so UI strings are not recoverable statically; the
observable behaviour is the documented one: F5 plays, F6 records, hotkeys work
from the tray, a speed slider changes replay tempo, and recordings save to a
compact `.rec` file.

PC Auto's `TinyTask.exe` reproduces the workflow with a text format instead of a
binary blob:

```bash
TinyTask.exe record            # capture mouse/keyboard into a .pcascript
TinyTask.exe run macro.pcascript
TinyTask.exe show macro.pcascript
TinyTask.exe convert macro.pcascript   # text DSL -> JSON
```

The real tool stores recordings in a packed binary `.rec`. No `.rec` sample was
supplied, so PC Auto does not pretend to read that format: `run` refuses a
`.rec` with an explicit message instead of guessing at its layout.

## 3. Virtual Controller 1.0.7.2 - the virtual gamepad

This is the interesting one: a .NET app (`mscoree.dll`, `VirtualController.UI.dll`)
that maps physical input onto **virtual game controllers**. Bundled pieces:

* `vJoyInterface.dll` (vJoy feeder) and `vGenInterface.dll` (Shaul Eizikovich's
  vGen virtual joystick interface).
* `ScpVBus/` - the SCP virtual bus driver (`ScpVBus.sys`, `scpvbus.cat`,
  `ScpVBus.inf`, `WdfCoinstaller01009.dll`, `devcon.exe`) that creates Xbox 360
  style pads.
* `RawInput.dll`, `LockHook.dll`, `WindowsHookLib.dll` - input capture and
  keyboard locking.
* `Profiles/*.vcd` - layouts.

### The `.vcd` profile format (decoded)

INI syntax with dotted keys. The parts that matter:

```ini
Binding.Count = 1
Binding.Bind0.Input.Device.Name = "Keyboard"
Binding.Bind0.Input.Control = 1          ; 1 = button
Binding.Bind0.Input.Number = 106         ; Windows virtual-key code (106 = numpad *)
Binding.Bind0.Output.Device.Name = "vXbox 1"
Binding.Bind0.Output.Control = 1         ; 1 = button, 3 = hat/POV
Binding.Bind0.Output.Number = 4096       ; XInput mask (4096 = A)
Binding.Bind0.Output.Modifier = 2        ; hat direction index + 1 (2=up, 3=down, 4=left, 5=right)
```

XInput masks: `0x0001` up, `0x0002` down, `0x0004` left, `0x0008` right,
`0x0010` start, `0x0020` back, `0x0040` L3, `0x0080` R3, `0x0100` LB, `0x0200` RB,
`0x1000` A, `0x2000` B, `0x4000` X, `0x8000` Y.

Each key usually appears twice: a press binding and a release binding whose
`Output.Modifier` is offset by `0xF2` (244-247). PC Auto deduplicates them.

Decoding the supplied `JUMPIG ( keyboard to ps ).vcd` gives exactly the layout
its name promises:

```
numpad8/2/7/9 -> hat up/down/left/right
numpad* / numpad/ -> A / B
numpad- / numpad+ -> X / Y
numpad4 / numpad6 -> LB / RB
```

### What PC Auto implements

`pcauto/core/gamepad.py` feeds a virtual Xbox 360 pad through ViGEm
(`vgamepad`) or vJoy (`pyvjoy`), falls back to a dry backend when neither driver
is installed, and **imports `.vcd` files directly**:

```bash
pcauto prompt "pad profile ~/profiles/JUMPIG.vcd"
pcauto prompt "pad press a"
pcauto prompt "pad stick left 0.5 -1"
```

```
GET  /api/gamepad              -> backend, held buttons, sticks, triggers, profile
POST /api/gamepad              -> {kind: button|dpad|stick|trigger|reset, ...}
POST /api/gamepad/profile      -> upload .vcd or .json, activates it
```

The Android app has a Gamepad tab (A/B/X/Y, LB/RB, Back/Start, hat, two analog
sticks), and the browser console has the same controls plus a profile uploader.

### Deliberate differences

* No kernel driver: ViGEmBus (or vJoy) is a prerequisite, installed by the user.
  Shipping `ScpVBus.sys` would mean shipping an unsigned kernel driver.
* No input hooking by default: PC Auto maps keys through its own executor and
  the phone UI. Hooking global input needs `pynput` and an explicit profile.
* No `.vcd` writing: import only, so a hand-edited profile cannot be clobbered.

## Summary of mappings

| Reference | Role | PC Auto equivalent |
|---|---|---|
| AnyDesk | full remote desktop | `pcauto/remote/anydesk.py` + "Full remote" buttons |
| TinyTask | record and replay input | `pcauto/desktop/tinytask.py`, `.pcascript` format |
| Virtual Controller | keyboard/mouse to virtual pad | `pcauto/core/gamepad.py`, `.vcd` import, pad actions |
| - | agent that watches the screen | `pcauto/core/agent.py`, `llm.py`, `capture.py` |
