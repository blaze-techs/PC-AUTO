"""``.pcascript`` - the TinyTask-compatible macro format.

Two dialects are accepted:

* **text DSL** - one command per line, human editable::

      # open notepad and save a note
      open notepad
      wait 0.8
      type "hello from PC Auto"
      key ctrl+s
      wait 0.5
      type "note.txt"
      key enter

* **JSON** - produced by the recorder and by the video planner::

      {"name": "save note", "version": 1, "loop": 1, "steps": [{"type": "open", ...}]}
"""
from __future__ import annotations

import json
import logging
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Iterable

from pcauto.core.actions import Action, parse_line

log = logging.getLogger(__name__)


@dataclass
class Script:
    name: str = "untitled"
    steps: list[Action] = field(default_factory=list)
    loop: int = 1
    speed: float = 1.0
    description: str = ""

    def to_dict(self) -> dict:
        return {
            "name": self.name,
            "version": 1,
            "description": self.description,
            "loop": self.loop,
            "speed": self.speed,
            "steps": [s.to_dict() for s in self.steps],
        }

    def save(self, path: str | Path) -> Path:
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(self.to_dict(), indent=2), encoding="utf-8")
        return path

    def lines(self) -> list[str]:
        out = []
        for action in self.steps:
            p = action.params
            t = action.type
            if t == "click":
                prefix = {"left": "click", "right": "rightclick", "middle": "middleclick"}[p.get("button", "left")]
                if int(p.get("clicks", 1)) > 1:
                    prefix = "doubleclick"
                out.append(f"{prefix} {p.get('x')} {p.get('y')}")
            elif t == "move":
                out.append(f"move {p.get('x')} {p.get('y')}")
            elif t == "drag":
                out.append(f"drag {p.get('x')} {p.get('y')} {p.get('to_x')} {p.get('to_y')}")
            elif t == "scroll":
                out.append(f"scroll {p.get('dx', 0)} {p.get('dy', 0)}")
            elif t == "type":
                out.append(f'type "{p.get("text", "")}"')
            elif t == "key":
                out.append(f"key {p.get('keys')}")
            elif t == "wait":
                out.append(f"wait {p.get('seconds')}")
            elif t == "open":
                out.append(f"open {p.get('target')}")
            elif t == "shell":
                out.append(f"shell {p.get('command')}")
            elif t == "speak":
                out.append(f'speak "{p.get("text", "")}"')
            elif t == "finish":
                out.append(f'finish "{p.get("summary", "")}"')
        return out


def load(path: str | Path) -> Script:
    path = Path(path)
    if path.suffix.lower() == ".rec":
        raise ValueError(
            "TinyTask .rec is a packed binary recording that PC Auto does not decode; "
            "re-record with `TinyTask record` or export to .pcascript first"
        )
    raw = path.read_text(encoding="utf-8")
    if path.suffix.lower() in {".json"} or raw.lstrip().startswith("{"):
        data = json.loads(raw)
        steps = [Action.from_dict(item) for item in data.get("steps", data.get("actions", []))]
        return Script(
            name=data.get("name", path.stem),
            steps=steps,
            loop=int(data.get("loop", 1)),
            speed=float(data.get("speed", 1.0)),
            description=data.get("description", ""),
        )
    return parse_text(raw, name=path.stem)


def parse_text(raw: str, name: str = "script") -> Script:
    steps: list[Action] = []
    for lineno, line in enumerate(raw.splitlines(), 1):
        stripped = line.strip()
        if not stripped or stripped.startswith("#") or stripped.startswith("//"):
            continue
        if stripped.startswith("name "):
            name = stripped[5:].strip().strip('"\'')
            continue
        try:
            steps.append(parse_line(stripped))
        except Exception as exc:
            raise ValueError(f"{name}:{lineno}: {exc}") from exc
    return Script(name=name, steps=steps)


def run(script: Script, executor, emit=None, should_stop=None) -> dict:
    """Play a script through the given executor. Returns a summary dict."""
    emit = emit or (lambda _m: None)
    executed = 0
    failures: list[str] = []
    started = time.time()
    for loop_index in range(max(1, script.loop)):
        emit({"t": "log", "level": "info", "text": f"script {script.name}: loop {loop_index + 1}/{script.loop}"})
        for index, action in enumerate(script.steps):
            if should_stop and should_stop():
                return {"name": script.name, "executed": executed, "failures": failures,
                        "seconds": time.time() - started, "stopped": True}
            try:
                executor.execute(action)
                executed += 1
                emit({"t": "step", "index": index, "action": action.to_dict(),
                      "description": action.describe(), "result": "ok", "error": ""})
            except Exception as exc:
                failures.append(f"{action.describe()}: {exc}")
                emit({"t": "step", "index": index, "action": action.to_dict(),
                      "description": action.describe(), "result": "", "error": str(exc)})
                if action.type == "finish":
                    break
    return {"name": script.name, "executed": executed, "failures": failures,
            "seconds": round(time.time() - started, 2)}


class Recorder:
    """Records human input into a script.

    ``pynput`` is optional; without it :meth:`add` can still be used to build a
    script programmatically or from the phone.
    """

    def __init__(self) -> None:
        self.steps: list[Action] = []
        self.started = time.time()
        self._last_ts = time.time()
        self._listeners: list = []

    def add(self, action: Action, gap: bool = True) -> None:
        now = time.time()
        if gap and self.steps:
            delta = now - self._last_ts
            if delta > 0.15:
                self.steps.append(Action.make("wait", seconds=round(min(delta, 3.0), 2)))
        self._last_ts = now
        self.steps.append(action)

    def start(self) -> bool:
        try:
            from pynput import keyboard, mouse  # type: ignore
        except Exception:
            log.info("pynput not installed: recording unavailable, use Script.add()")
            return False

        def on_click(x, y, button, pressed):
            if pressed:
                self.add(Action.make("click", x=int(x), y=int(y), button=str(button).split(".")[-1]))

        def on_scroll(x, y, dx, dy):
            self.add(Action.make("scroll", dx=int(dx), dy=int(dy)))

        def on_press(key):
            try:
                name = key.char
            except AttributeError:
                name = str(key).replace("Key.", "")
            if name:
                self.add(Action.make("key", keys=name))

        self._listeners = [mouse.Listener(on_click=on_click, on_scroll=on_scroll),
                           keyboard.Listener(on_press=on_press)]
        for listener in self._listeners:
            listener.start()
        return True

    def stop(self) -> Script:
        for listener in self._listeners:
            try:
                listener.stop()
            except Exception:
                pass
        self._listeners = []
        return Script(name=time.strftime("recording-%Y%m%d-%H%M%S"), steps=self.steps)


def from_actions(actions: Iterable[Action], name: str = "task") -> Script:
    return Script(name=name, steps=list(actions))
