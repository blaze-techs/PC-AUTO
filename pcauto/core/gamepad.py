"""Virtual gamepad: turn keyboard, agent or phone input into controller input.

This is the piece "Virtual Controller" does on Windows.  It feeds a *virtual*
Xbox 360 pad so games see a real controller, and it imports the ``.vcd``
profiles that tool writes so existing keyboard-to-pad layouts keep working.

Backends, in order of preference:

* ``vgamepad`` -> ViGEmBus (modern replacement for ScpVBus, same idea)
* ``pyvjoy``   -> vJoy driver
* ``dry``      -> records calls, used by tests and ``--dry-run``
"""
from __future__ import annotations

import configparser
import logging
import os
import re
import threading
from dataclasses import dataclass, field
from typing import Any

log = logging.getLogger(__name__)

# XInput button masks, the numbers a .vcd profile stores in Output.Number
XINPUT_BUTTONS: dict[int, str] = {
    0x0001: "dpad_up",
    0x0002: "dpad_down",
    0x0004: "dpad_left",
    0x0008: "dpad_right",
    0x0010: "start",
    0x0020: "back",
    0x0040: "left_thumb",
    0x0080: "right_thumb",
    0x0100: "left_shoulder",
    0x0200: "right_shoulder",
    0x1000: "a",
    0x2000: "b",
    0x4000: "x",
    0x8000: "y",
}
BUTTON_NAMES = {
    "a": 0x1000, "b": 0x2000, "x": 0x4000, "y": 0x8000,
    "lb": 0x0100, "left_shoulder": 0x0100, "rb": 0x0200, "right_shoulder": 0x0200,
    "start": 0x0010, "back": 0x0020, "select": 0x0020,
    "ls": 0x0040, "left_thumb": 0x0040, "rs": 0x0080, "right_thumb": 0x0080,
    "dpad_up": 0x0001, "dpad_down": 0x0002, "dpad_left": 0x0004, "dpad_right": 0x0008,
    "up": 0x0001, "down": 0x0002, "left": 0x0004, "right": 0x0008,
}
POV_ORDER = {1: "up", 2: "down", 3: "left", 4: "right"}

VIGEM_BUTTONS = {
    "a": "XUSB_GAMEPAD_A", "b": "XUSB_GAMEPAD_B",
    "x": "XUSB_GAMEPAD_X", "y": "XUSB_GAMEPAD_Y",
    "left_shoulder": "XUSB_GAMEPAD_LEFT_SHOULDER", "right_shoulder": "XUSB_GAMEPAD_RIGHT_SHOULDER",
    "back": "XUSB_GAMEPAD_BACK", "start": "XUSB_GAMEPAD_START",
    "left_thumb": "XUSB_GAMEPAD_LEFT_THUMB", "right_thumb": "XUSB_GAMEPAD_RIGHT_THUMB",
    "dpad_up": "XUSB_GAMEPAD_DPAD_UP", "dpad_down": "XUSB_GAMEPAD_DPAD_DOWN",
    "dpad_left": "XUSB_GAMEPAD_DPAD_LEFT", "dpad_right": "XUSB_GAMEPAD_DPAD_RIGHT",
}

VK_NAMES: dict[int, str] = {
    8: "backspace", 9: "tab", 13: "enter", 16: "shift", 17: "ctrl", 18: "alt",
    19: "pause", 20: "capslock", 27: "esc", 32: "space", 33: "pageup", 34: "pagedown",
    35: "end", 36: "home", 37: "left", 38: "up", 39: "right", 40: "down",
    45: "insert", 46: "delete",
    96: "numpad0", 97: "numpad1", 98: "numpad2", 99: "numpad3", 100: "numpad4",
    101: "numpad5", 102: "numpad6", 103: "numpad7", 104: "numpad8", 105: "numpad9",
    106: "numpad*", 107: "numpad+", 109: "numpad-", 110: "numpad.", 111: "numpad/",
    186: ";", 187: "=", 188: ",", 189: "-", 190: ".", 191: "/", 192: "`",
    219: "[", 220: "\\", 221: "]", 222: "'",
}
for _i in range(26):
    VK_NAMES[65 + _i] = chr(97 + _i)
for _i in range(10):
    VK_NAMES[48 + _i] = str(_i)
for _i in range(12):
    VK_NAMES[112 + _i] = f"f{_i + 1}"


def vk_name(code: int) -> str:
    return VK_NAMES.get(int(code), f"vk{code}")


@dataclass
class PadBinding:
    """One physical input mapped to one virtual controller output."""

    vk: int
    kind: str          # "button" or "dpad"
    value: str         # button name such as "a", or hat direction such as "up"

    def to_dict(self) -> dict[str, Any]:
        return {"vk": self.vk, "key": vk_name(self.vk), "kind": self.kind, "value": self.value}


@dataclass
class PadProfile:
    """A keyboard-to-pad layout, compatible with Virtual Controller ``.vcd`` files."""

    name: str = "default"
    bindings: list[PadBinding] = field(default_factory=list)
    pad_index: int = 1

    # ------------------------------------------------------------------ import
    @classmethod
    def from_vcd(cls, text: str, name: str = "") -> "PadProfile":
        """Parse a Virtual Controller ``.vcd`` profile (INI, dotted keys)."""
        parser = configparser.ConfigParser(delimiters=("=",), strict=False,
                                           interpolation=None, comment_prefixes=("#", ";"))
        parser.optionxform = str
        parser.read_string("[profile]\n" + text)
        section = parser["profile"] if parser.has_section("profile") else {}

        indices = sorted({
            int(m.group(1))
            for key in section
            if (m := re.match(r"Binding\.Bind(\d+)\.", key))
        })

        bindings: list[PadBinding] = []
        pad_index = 1
        for i in indices:
            get = lambda suffix: (section.get(f"Binding.Bind{i}.{suffix}") or "").strip()
            input_device = get("Input.Device.Name").strip('"')
            output_device = get("Output.Device.Name").strip('"')
            if "keyboard" not in input_device.lower():
                continue
            if "vxbox" not in output_device.lower():
                continue
            if (m := re.search(r"(\d+)", output_device)):
                pad_index = int(m.group(1))
            try:
                vk = int(get("Input.Number"))
                control = int(get("Output.Control"))
                number = int(get("Output.Number"))
                modifier = int(get("Output.Modifier") or 0)
            except ValueError:
                continue
            if control == 1 and number in XINPUT_BUTTONS:
                bindings.append(PadBinding(vk, "button", XINPUT_BUTTONS[number]))
            elif control == 3:
                # hat direction is a 1-based index (2=up, 3=down, 4=left, 5=right);
                # 0xF4.. entries are the matching releases
                direction = POV_ORDER.get(modifier - 1)
                if direction:
                    bindings.append(PadBinding(vk, "dpad", direction))

        # .vcd stores one binding per direction (press and release), so dedupe
        unique: list[PadBinding] = []
        seen: set[tuple[int, str, str]] = set()
        for binding in bindings:
            key = (binding.vk, binding.kind, binding.value)
            if key not in seen:
                seen.add(key)
                unique.append(binding)
        return cls(name=name or "imported", bindings=unique, pad_index=pad_index)

    @classmethod
    def load(cls, path: str) -> "PadProfile":
        with open(path, "r", encoding="utf-8", errors="replace") as handle:
            text = handle.read()
        stem = os.path.splitext(os.path.basename(path))[0]
        if path.lower().endswith(".json"):
            import json

            data = json.loads(text)
            return cls.from_dict(data)
        return cls.from_vcd(text, name=stem)

    # ------------------------------------------------------------------ export
    def to_dict(self) -> dict[str, Any]:
        return {"name": self.name, "pad_index": self.pad_index,
                "bindings": [b.to_dict() for b in self.bindings]}

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "PadProfile":
        bindings = [
            PadBinding(int(b["vk"]), str(b.get("kind", "button")), str(b["value"]))
            for b in data.get("bindings", [])
        ]
        return cls(str(data.get("name", "profile")), bindings, int(data.get("pad_index", 1)))

    def describe(self) -> str:
        if not self.bindings:
            return f"{self.name}: no keyboard bindings"
        parts = [f"{vk_name(b.vk)}->{b.value}" for b in self.bindings[:12]]
        more = "" if len(self.bindings) <= 12 else f" (+{len(self.bindings) - 12} more)"
        return f"{self.name}: " + ", ".join(parts) + more


class Gamepad:
    """Feeds a virtual Xbox 360 pad from buttons, sticks and triggers."""

    def __init__(self, force: str | None = None, pad_index: int = 1) -> None:
        self.pad_index = pad_index
        self.backend_name = "dry"
        self._device: Any = None
        self._lock = threading.RLock()
        self._held: set[str] = set()
        self._sticks = {"left": (0.0, 0.0), "right": (0.0, 0.0)}
        self._triggers = {"lt": 0.0, "rt": 0.0}
        self.profile: PadProfile | None = None
        self._open(force)

    # ------------------------------------------------------------------ setup
    def _open(self, force: str | None) -> None:
        if force == "dry":
            return
        try:
            import vgamepad  # type: ignore

            self._vg = vgamepad
            self._device = vgamepad.VX360Gamepad()
            self.backend_name = "vigem"
            log.info("gamepad backend: ViGEm (vXbox 360)")
            return
        except Exception as exc:  # pragma: no cover - driver dependent
            log.debug("vgamepad unavailable: %s", exc)
        try:
            import pyvjoy  # type: ignore

            self._vjoy = pyvjoy
            self._device = pyvjoy.VJoyDevice(self.pad_index)
            self.backend_name = "vjoy"
            log.info("gamepad backend: vJoy device %s", self.pad_index)
            return
        except Exception as exc:  # pragma: no cover - driver dependent
            log.debug("pyvjoy unavailable: %s", exc)
        log.info("gamepad backend: dry (install ViGEmBus + vgamepad for real output)")

    # ---------------------------------------------------------------- helpers
    def _button_mask(self, name: str) -> int:
        mask = BUTTON_NAMES.get(name.lower())
        if mask is None:
            raise ValueError(f"unknown pad button: {name}")
        return mask

    def _push(self) -> None:
        device = self._device
        if device is None:
            return
        if self.backend_name == "vigem":
            device.reset_buttons()
            for name in self._held:
                member = getattr(self._vg.XUSB_BUTTON, VIGEM_BUTTONS[name], None)
                if member is not None:
                    device.press_button(button=member)
            lx, ly = self._sticks["left"]
            rx, ry = self._sticks["right"]
            device.left_joystick_float(x_value_float=lx, y_value_float=ly)
            device.right_joystick_float(x_value_float=rx, y_value_float=ry)
            device.left_trigger_float(value_float=self._triggers["lt"])
            device.right_trigger_float(value_float=self._triggers["rt"])
            device.update()
        elif self.backend_name == "vjoy":
            order = ["a", "b", "x", "y", "left_shoulder", "right_shoulder",
                     "back", "start", "left_thumb", "right_thumb"]
            for index, name in enumerate(order, start=1):
                device.set_button(index, 1 if name in self._held else 0)
            lx, ly = self._sticks["left"]
            device.set_axis(self._vjoy.HID_USAGE_X, int((lx + 1) * 16383))
            device.set_axis(self._vjoy.HID_USAGE_Y, int((ly + 1) * 16383))
            rx, ry = self._sticks["right"]
            device.set_axis(self._vjoy.HID_USAGE_RX, int((rx + 1) * 16383))
            device.set_axis(self._vjoy.HID_USAGE_RY, int((ry + 1) * 16383))
            device.set_axis(self._vjoy.HID_USAGE_Z, int(self._triggers["lt"] * 32767))

    # ------------------------------------------------------------------ public
    def button(self, name: str, pressed: bool = True) -> str:
        mask = self._button_mask(name)
        canonical = XINPUT_BUTTONS[mask]
        with self._lock:
            if pressed:
                self._held.add(canonical)
            else:
                self._held.discard(canonical)
            self._push()
        return f"{'press' if pressed else 'release'} {canonical}"

    def dpad(self, direction: str) -> str:
        names = {"up": "dpad_up", "down": "dpad_down", "left": "dpad_left", "right": "dpad_right"}
        with self._lock:
            for name in names.values():
                self._held.discard(name)
            if direction and direction != "none":
                for part in str(direction).replace("_", " ").split():
                    if part not in names:
                        raise ValueError(f"unknown dpad direction: {direction}")
                    self._held.add(names[part])
            self._push()
        return f"dpad {direction}"

    def stick(self, side: str, x: float, y: float) -> str:
        side = side.lower()
        if side not in self._sticks:
            raise ValueError(f"stick must be 'left' or 'right', got {side!r}")
        x = max(-1.0, min(1.0, float(x)))
        y = max(-1.0, min(1.0, float(y)))
        with self._lock:
            self._sticks[side] = (x, y)
            self._push()
        return f"{side} stick {x:.2f},{y:.2f}"

    def trigger(self, side: str, value: float) -> str:
        side = side.lower()
        if side not in self._triggers:
            raise ValueError(f"trigger must be 'lt' or 'rt', got {side!r}")
        with self._lock:
            self._triggers[side] = max(0.0, min(1.0, float(value)))
            self._push()
        return f"{side} {value:.2f}"

    def reset(self) -> str:
        with self._lock:
            self._held.clear()
            self._sticks = {"left": (0.0, 0.0), "right": (0.0, 0.0)}
            self._triggers = {"lt": 0.0, "rt": 0.0}
            self._push()
        return "gamepad reset"

    # ---------------------------------------------------------------- profiles
    def apply_profile(self, profile: PadProfile) -> str:
        self.profile = profile
        return f"profile {profile.name}: {len(profile.bindings)} binding(s)"

    def clear_profile(self) -> str:
        self.profile = None
        return "profile cleared"

    def handle_key(self, vk: int, pressed: bool) -> str | None:
        """Route a physical key through the loaded profile. Returns a description."""
        profile = self.profile
        if profile is None:
            return None
        hits = [b for b in profile.bindings if b.vk == int(vk)]
        if not hits:
            return None
        with self._lock:
            for binding in hits:
                if binding.kind == "dpad":
                    if pressed:
                        self.dpad(binding.value)
                    elif binding.value in {"up", "down", "left", "right"}:
                        self.dpad("none")
                elif pressed:
                    self._held.add(binding.value)
                else:
                    self._held.discard(binding.value)
            self._push()
        return f"{vk_name(vk)} {'down' if pressed else 'up'} -> " + ", ".join(b.value for b in hits)

    def status(self) -> dict[str, Any]:
        return {
            "backend": self.backend_name,
            "pad_index": self.pad_index,
            "buttons": sorted(self._held),
            "left_stick": list(self._sticks["left"]),
            "right_stick": list(self._sticks["right"]),
            "triggers": dict(self._triggers),
            "profile": self.profile.name if self.profile else None,
            "bindings": len(self.profile.bindings) if self.profile else 0,
        }


_gamepad: Gamepad | None = None


def get_gamepad(force: str | None = None) -> Gamepad:
    """Process-wide gamepad so profiles and held buttons survive between calls."""
    global _gamepad
    if _gamepad is None:
        _gamepad = Gamepad(force=force)
    return _gamepad
