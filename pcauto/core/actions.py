"""Action schema for PC Auto.

An *action* is the only thing the agent is allowed to do to a computer.  Every
model reply, script line and remote command is normalised into this type so the
executor, the safety guard and the audit log all speak one language.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from typing import Any

# action type -> allowed parameters
SCHEMA: dict[str, set[str]] = {
    "move": {"x", "y", "duration"},
    "click": {"x", "y", "button", "clicks", "interval", "duration"},
    "drag": {"x", "y", "to_x", "to_y", "button", "duration"},
    "scroll": {"x", "y", "dx", "dy"},
    "type": {"text", "interval"},
    "key": {"keys"},
    "wait": {"seconds"},
    "open": {"target"},
    "shell": {"command", "cwd", "timeout"},
    "annotate": {"shape"},
    "speak": {"text"},
    "ask": {"text"},
    "screenshot": set(),
    "pad_button": {"button", "pressed"},
    "pad_dpad": {"direction"},
    "pad_stick": {"stick", "x", "y"},
    "pad_trigger": {"trigger", "value"},
    "pad_profile": {"path", "text", "action"},
    "pad_reset": set(),
    "power": {"name", "delay", "mac"},
    "camera": {"action", "path"},
    "finish": {"summary"},
}

# model/script spelling -> canonical type
ALIASES = {
    "left_click": "click",
    "mouse_click": "click",
    "double_click": "click",
    "right_click": "click",
    "middle_click": "click",
    "move_mouse": "move",
    "mouse_move": "move",
    "type_text": "type",
    "write": "type",
    "keypress": "key",
    "press": "key",
    "hotkey": "key",
    "key_combo": "key",
    "delay": "wait",
    "sleep": "wait",
    "launch": "open",
    "run": "open",
    "exec": "shell",
    "bash": "shell",
    "draw": "annotate",
    "say": "speak",
    "done": "finish",
    "complete": "finish",
    "stop": "finish",
    "gamepad_button": "pad_button",
    "gamepad_press": "pad_button",
    "pad_press": "pad_button",
    "controller_button": "pad_button",
    "gamepad_dpad": "pad_dpad",
    "pad_hat": "pad_dpad",
    "gamepad_stick": "pad_stick",
    "pad_joystick": "pad_stick",
    "gamepad_trigger": "pad_trigger",
    "pad_load_profile": "pad_profile",
    "gamepad_profile": "pad_profile",
    "pad_clear": "pad_reset",
    "power_control": "power",
    "shutdown": "power",
    "restart": "power",
    "sleep_pc": "power",
    "wake_on_lan": "power",
    "camera_shot": "camera",
    "webcam": "camera",
}

_NUMERIC = {"x", "y", "to_x", "to_y", "dx", "dy", "clicks", "seconds", "duration", "interval", "timeout"}


@dataclass
class Action:
    type: str
    params: dict[str, Any] = field(default_factory=dict)

    # ------------------------------------------------------------------ build
    @classmethod
    def make(cls, type_: str, **params: Any) -> "Action":
        return cls.from_dict({"type": type_, **params})

    @classmethod
    def from_dict(cls, raw: dict[str, Any] | str) -> "Action":
        if isinstance(raw, str):
            return parse_line(raw)
        if not isinstance(raw, dict):
            raise ValueError(f"action must be an object, got {type(raw).__name__}")

        data = dict(raw)
        # pop lazily: a dict may carry both "type" and an "action" parameter
        type_ = str(data.pop("type", None) or data.pop("action", None) or data.pop("name", "")).strip().lower()
        if not type_:
            raise ValueError("action is missing a type")
        type_ = ALIASES.get(type_, type_)

        # aliases can imply parameters, e.g. {"type": "double_click"}
        original = str(raw.get("type", raw.get("action", ""))).lower()
        if original == "double_click":
            data.setdefault("clicks", 2)
        elif original == "right_click":
            data.setdefault("button", "right")
        elif original == "middle_click":
            data.setdefault("button", "middle")
        elif type_ == "power" and original in {"shutdown", "restart", "wake_on_lan"} and "name" not in data:
            data["name"] = {"wake_on_lan": "wake"}.get(original, original)

        if type_ not in SCHEMA:
            raise ValueError(f"unknown action type: {type_!r}")

        allowed = SCHEMA[type_]
        params = {k: v for k, v in data.items() if k in allowed}
        ignored = set(data) - allowed
        if ignored:
            params.setdefault("_ignored", sorted(ignored))

        params = _coerce(params, type_)
        action = cls(type_, params)
        action.validate()
        return action

    # ----------------------------------------------------------------- checks
    def validate(self) -> None:
        p = self.params
        if self.type in {"move", "click", "drag", "scroll"}:
            for axis in ("x", "y"):
                if axis in p and p[axis] is not None:
                    if not isinstance(p[axis], (int, float)) or p[axis] < 0:
                        raise ValueError(f"{self.type}.{axis} must be a non-negative number")
        if self.type == "drag" and ("to_x" not in p or "to_y" not in p):
            raise ValueError("drag requires to_x and to_y")
        if self.type in {"type", "speak", "ask"} and not str(p.get("text", "")).strip():
            raise ValueError(f"{self.type} requires non-empty text")
        if self.type == "key" and not str(p.get("keys", "")).strip():
            raise ValueError("key requires a combo such as 'ctrl+s'")
        if self.type == "open" and not str(p.get("target", "")).strip():
            raise ValueError("open requires a target")
        if self.type == "shell" and not str(p.get("command", "")).strip():
            raise ValueError("shell requires a command")
        if self.type == "wait" and float(p.get("seconds", 0)) <= 0:
            raise ValueError("wait requires a positive number of seconds")
        if self.type == "click":
            button = p.get("button", "left")
            if button not in {"left", "right", "middle"}:
                raise ValueError(f"unsupported mouse button: {button}")
        if self.type == "pad_button" and not str(p.get("button", "")).strip():
            raise ValueError("pad_button requires a button such as 'a' or 'lb'")
        if self.type == "pad_dpad" and not str(p.get("direction", "")).strip():
            raise ValueError("pad_dpad requires a direction")
        if self.type == "pad_stick":
            if p.get("stick", "left") not in {"left", "right"}:
                raise ValueError("pad_stick.stick must be 'left' or 'right'")
            for axis in ("x", "y"):
                if axis in p and not -1.0 <= float(p[axis]) <= 1.0:
                    raise ValueError(f"pad_stick.{axis} must be between -1 and 1")
        if self.type == "pad_trigger":
            if p.get("trigger", "lt") not in {"lt", "rt"}:
                raise ValueError("pad_trigger.trigger must be 'lt' or 'rt'")
        if self.type == "pad_profile" and not (p.get("path") or p.get("text") or p.get("action") == "clear"):
            raise ValueError("pad_profile requires a path, inline text or action='clear'")
        if self.type == "power":
            name = str(p.get("name", "")).lower()
            if name not in {"sleep", "hibernate", "shutdown", "restart", "lock", "logoff", "cancel",
                            "wake", "wol", "wake_timer"}:
                raise ValueError(f"unknown power action {name!r}")
        if self.type == "camera" and str(p.get("action", "snapshot")) not in {"snapshot", "record", "stop"}:
            raise ValueError("camera action must be snapshot, record or stop")

    # ------------------------------------------------------------- accessors
    @property
    def point(self) -> tuple[float, float] | None:
        if "x" in self.params and "y" in self.params:
            return float(self.params["x"]), float(self.params["y"])
        return None

    def to_dict(self) -> dict[str, Any]:
        return {"type": self.type, **{k: v for k, v in self.params.items() if k != "_ignored"}}

    def describe(self) -> str:
        p, t = self.params, self.type
        if t == "click":
            return f"click {p.get('button', 'left')} at ({p.get('x')}, {p.get('y')})"
        if t == "move":
            return f"move cursor to ({p.get('x')}, {p.get('y')})"
        if t == "drag":
            return f"drag ({p.get('x')}, {p.get('y')}) -> ({p.get('to_x')}, {p.get('to_y')})"
        if t == "scroll":
            return f"scroll by ({p.get('dx', 0)}, {p.get('dy', 0)})"
        if t == "type":
            text = str(p.get("text", ""))
            return f"type {text[:60]!r}" + ("..." if len(text) > 60 else "")
        if t == "key":
            return f"press {p.get('keys')}"
        if t == "wait":
            return f"wait {p.get('seconds')}s"
        if t == "open":
            return f"open {p.get('target')}"
        if t == "shell":
            return f"run {p.get('command')}"
        if t == "annotate":
            return f"annotate {p.get('shape', {}).get('kind', 'shape')}"
        if t == "speak":
            return f"say {str(p.get('text', ''))[:60]!r}"
        if t == "ask":
            return f"ask {str(p.get('text', ''))[:60]!r}"
        if t == "screenshot":
            return "capture screenshot"
        if t == "pad_button":
            return f"pad {'press' if p.get('pressed', True) else 'release'} {p.get('button')}"
        if t == "pad_dpad":
            return f"pad dpad {p.get('direction')}"
        if t == "pad_stick":
            return f"pad {p.get('stick', 'left')} stick ({p.get('x', 0)}, {p.get('y', 0)})"
        if t == "pad_trigger":
            return f"pad {p.get('trigger', 'lt')} {p.get('value', 0)}"
        if t == "pad_profile":
            return f"pad profile {p.get('path') or p.get('action') or 'inline'}"
        if t == "pad_reset":
            return "pad reset"
        if t == "power":
            return f"power {p.get('name')}"
        if t == "camera":
            return f"camera {p.get('action', 'snapshot')}"
        if t == "finish":
            return f"finish: {p.get('summary', '')}"
        return t

    def __str__(self) -> str:  # pragma: no cover - debug helper
        return self.describe()


def _coerce(params: dict[str, Any], type_: str) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for key, value in params.items():
        if key == "_ignored":
            out[key] = value
            continue
        if key in _NUMERIC and value is not None:
            if type_ == "pad_stick" and key in {"x", "y"}:
                out[key] = float(value)
                continue
            if type_ == "pad_trigger" and key == "value":
                out[key] = float(value)
                continue
            try:
                out[key] = float(value) if key in {"seconds", "duration", "interval"} else int(float(value))
            except (TypeError, ValueError):
                out[key] = value
            continue
        out[key] = value
    if type_ == "click":
        out.setdefault("button", "left")
        out.setdefault("clicks", 1)
    if type_ == "type":
        out.setdefault("interval", 0.02)
    if type_ == "scroll" and "dy" not in out and "dx" not in out:
        out["dy"] = -3
    if type_ == "pad_button":
        out.setdefault("pressed", True)
        if isinstance(out["pressed"], str):
            out["pressed"] = out["pressed"].strip().lower() not in {"false", "0", "no", "off", "up"}
    if type_ == "pad_stick":
        out.setdefault("stick", "left")
        out["x"] = float(out.get("x", 0))
        out["y"] = float(out.get("y", 0))
    if type_ == "power":
        out["name"] = str(out.get("name", "sleep")).lower()
    if type_ == "camera":
        out.setdefault("action", "snapshot")
    if type_ == "pad_trigger":
        out.setdefault("trigger", "lt")
        out["value"] = float(out.get("value", 1))
    if type_ == "pad_dpad":
        out["direction"] = str(out.get("direction", "none")).strip().lower()
    if type_ == "finish":
        out.setdefault("summary", "task complete")
    return out


# --------------------------------------------------------------------- parsing
def split_keys(combo: str) -> list[str]:
    """'ctrl+shift+s' -> ['ctrl', 'shift', 's']"""
    parts = [p.strip().lower() for p in re.split(r"[+\-\s]+", combo) if p.strip()]
    return parts or [combo.strip().lower()]


def parse_line(line: str) -> Action:
    """Parse one line of the ``.pcascript`` text DSL.

    Examples::

        click 120 480
        doubleclick 300 200
        rightclick 40 40
        move 10 10
        type "hello world"
        key ctrl+s
        wait 1.5
        open notepad
        shell echo hi
        speak "done"
        finish
    """
    text = line.strip()
    if not text or text.startswith("#") or text.startswith("//"):
        raise ValueError("empty or comment line")

    cmd, _, rest = text.partition(" ")
    cmd = cmd.lower().strip(":")
    rest = rest.strip()

    if cmd in {"click", "doubleclick", "double_click", "rightclick", "right_click", "middleclick"}:
        nums = [int(float(n)) for n in re.findall(r"-?\d+(?:\.\d+)?", rest)][:2]
        if len(nums) != 2:
            raise ValueError(f"{cmd} needs x y")
        params: dict[str, Any] = {"x": nums[0], "y": nums[1]}
        if cmd.startswith("double"):
            params["clicks"] = 2
        if cmd.startswith("right"):
            params["button"] = "right"
        if cmd.startswith("middle"):
            params["button"] = "middle"
        return Action.from_dict({"type": "click", **params})
    if cmd in {"move", "moveto"}:
        nums = [int(float(n)) for n in re.findall(r"-?\d+(?:\.\d+)?", rest)][:2]
        if len(nums) != 2:
            raise ValueError("move needs x y")
        return Action.from_dict({"type": "move", "x": nums[0], "y": nums[1]})
    if cmd == "drag":
        nums = [int(float(n)) for n in re.findall(r"-?\d+(?:\.\d+)?", rest)][:4]
        if len(nums) != 4:
            raise ValueError("drag needs x y to_x to_y")
        return Action.from_dict({"type": "drag", "x": nums[0], "y": nums[1], "to_x": nums[2], "to_y": nums[3]})
    if cmd == "scroll":
        nums = [int(float(n)) for n in re.findall(r"-?\d+(?:\.\d+)?", rest)][:2]
        if len(nums) != 2:
            raise ValueError("scroll needs dx dy")
        return Action.from_dict({"type": "scroll", "dx": nums[0], "dy": nums[1]})
    if cmd in {"type", "text", "say", "speak", "ask"}:
        value = unquote(rest)
        kind = {"say": "speak", "text": "type"}.get(cmd, cmd)
        return Action.from_dict({"type": kind, "text": value})
    if cmd in {"key", "press", "hotkey"}:
        return Action.from_dict({"type": "key", "keys": unquote(rest)})
    if cmd in {"wait", "sleep", "delay"}:
        return Action.from_dict({"type": "wait", "seconds": float(rest or 1)})
    if cmd in {"open", "launch", "run"}:
        return Action.from_dict({"type": "open", "target": unquote(rest)})
    if cmd in {"shell", "exec", "sh"}:
        return Action.from_dict({"type": "shell", "command": rest})
    if cmd == "annotate":
        shape = json.loads(rest) if rest.startswith("{") else {"kind": rest or "circle"}
        return Action.from_dict({"type": "annotate", "shape": shape})
    if cmd in {"finish", "done", "stop"}:
        return Action.from_dict({"type": "finish", "summary": unquote(rest) or "done"})
    if cmd in {"pad", "gamepad"}:
        return _parse_pad(rest)
    if cmd in {"power", "pc"}:
        return _parse_power(rest)
    if cmd in {"camera", "webcam"}:
        return _parse_camera(rest)
    raise ValueError(f"unknown script command: {cmd!r}")


def _parse_pad(rest: str) -> Action:
    """``pad press a``, ``pad release lb``, ``pad dpad up``, ``pad stick left 0.5 -1``,
    ``pad trigger rt 0.8``, ``pad profile path.vcd``, ``pad reset``."""
    parts = rest.split()
    if not parts:
        raise ValueError("pad needs a sub-command: press, release, dpad, stick, trigger, profile, reset")
    sub, args = parts[0].lower(), parts[1:]
    if sub in {"press", "release"}:
        if not args:
            raise ValueError(f"pad {sub} needs a button name")
        return Action.from_dict({"type": "pad_button", "button": args[0], "pressed": sub == "press"})
    if sub in {"dpad", "hat"}:
        return Action.from_dict({"type": "pad_dpad", "direction": args[0] if args else "none"})
    if sub in {"stick", "joystick"}:
        stick = args[0] if args and args[0].lower() in {"left", "right"} else "left"
        nums = args[1:] if stick == args[0] and args and args[0].lower() in {"left", "right"} else args
        if len(nums) < 2:
            raise ValueError("pad stick needs x y, e.g. 'pad stick left 0.5 -1'")
        return Action.from_dict({"type": "pad_stick", "stick": stick, "x": float(nums[0]), "y": float(nums[1])})
    if sub == "trigger":
        trigger = args[0].lower() if args else "lt"
        value = float(args[1]) if len(args) > 1 else 1.0
        return Action.from_dict({"type": "pad_trigger", "trigger": trigger, "value": value})
    if sub == "profile":
        if not args:
            raise ValueError("pad profile needs a path or 'clear'")
        if args[0].lower() == "clear":
            return Action.from_dict({"type": "pad_profile", "action": "clear"})
        return Action.from_dict({"type": "pad_profile", "path": " ".join(args)})
    if sub == "reset":
        return Action.from_dict({"type": "pad_reset"})
    raise ValueError(f"unknown pad sub-command: {sub!r}")


def _parse_power(rest: str) -> Action:
    """``power sleep``, ``power shutdown 60``, ``power wake aa:bb:cc:dd:ee:ff``."""
    parts = rest.split()
    if not parts:
        raise ValueError("power needs an action: sleep, hibernate, shutdown, restart, lock, logoff, cancel, wake")
    name = parts[0].lower()
    params: dict[str, Any] = {"type": "power", "name": name}
    if name in {"wake", "wol"}:
        if len(parts) > 1:
            params["mac"] = parts[1]
    elif len(parts) > 1 and parts[1].isdigit():
        params["delay"] = int(parts[1])
    return Action.from_dict(params)


def _parse_camera(rest: str) -> Action:
    """``camera shot``, ``camera record``, ``camera stop``."""
    sub = (rest.strip().split() or ["shot"])[0].lower()
    action = {"shot": "snapshot", "snapshot": "snapshot", "record": "record", "stop": "stop"}.get(sub)
    if action is None:
        raise ValueError(f"unknown camera sub-command: {sub!r}")
    return Action.from_dict({"type": "camera", "action": action})


def unquote(value: str) -> str:
    value = value.strip()
    if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
        return value[1:-1]
    return value


def parse_actions(raw: Any) -> list[Action]:
    """Accept a model reply (dict, list, JSON string or newline script)."""
    if raw is None:
        return []
    if isinstance(raw, Action):
        return [raw]
    if isinstance(raw, str):
        text = raw.strip()
        if not text:
            return []
        if text.startswith("{") or text.startswith("["):
            return parse_actions(json.loads(text))
        return [parse_line(line) for line in text.splitlines() if line.strip() and not line.strip().startswith("#")]
    if isinstance(raw, dict):
        if "steps" in raw and isinstance(raw["steps"], list):
            return [a for step in raw["steps"] for a in parse_actions(step)]
        if "actions" in raw and isinstance(raw["actions"], list):
            return [a for step in raw["actions"] for a in parse_actions(step)]
        return [Action.from_dict(raw)]
    if isinstance(raw, list):
        out: list[Action] = []
        for item in raw:
            out.extend(parse_actions(item))
        return out
    raise ValueError(f"cannot parse actions from {type(raw).__name__}")
