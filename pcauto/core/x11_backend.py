"""Linux/X11 backend used for development and CI screenshots.

Prefers ``pyautogui`` when installed, then ``xdotool``.  With no display the
backend reports ``available = False`` so :func:`pcauto.core.backend.get_backend`
falls back to dry-run mode.
"""
from __future__ import annotations

import logging
import os
import shutil
import subprocess
import time

from pcauto.core.actions import split_keys
from pcauto.core.backend import Backend, interpolate

log = logging.getLogger(__name__)


class X11Backend(Backend):
    name = "x11"

    def __init__(self) -> None:
        self._pyautogui = None
        self._xdotool = shutil.which("xdotool")
        self.available = bool(os.environ.get("DISPLAY")) or bool(os.environ.get("WAYLAND_DISPLAY"))
        if self.available:
            try:
                import pyautogui  # type: ignore

                pyautogui.FAILSAFE = False
                self._pyautogui = pyautogui
            except Exception:  # pragma: no cover - optional dep
                log.debug("pyautogui not installed")

    # ---------------------------------------------------------------- helpers
    def _xdo(self, *args: str) -> str:
        if not self._xdotool:
            raise RuntimeError("xdotool is required for the X11 backend")
        return subprocess.run([self._xdotool, *args], capture_output=True, text=True).stdout

    def screen_size(self) -> tuple[int, int]:
        if self._pyautogui:
            return tuple(self._pyautogui.size())  # type: ignore[return-value]
        if self._xdotool:
            out = self._xdo("getdisplaygeometry").split()
            if len(out) == 2:
                return int(out[0]), int(out[1])
        return 1920, 1080

    def cursor_pos(self) -> tuple[int, int]:
        if self._pyautogui:
            pos = self._pyautogui.position()
            return int(pos[0]), int(pos[1])
        if self._xdotool:
            out = self._xdo("getmouselocation", "--shell")
            values = dict(line.split("=") for line in out.splitlines() if "=" in line)
            return int(values.get("X", 0)), int(values.get("Y", 0))
        return 0, 0

    def move(self, x: int, y: int, duration: float = 0.0) -> None:
        if self._pyautogui:
            self._pyautogui.moveTo(int(x), int(y), duration=duration or None)
        elif self._xdotool:
            self._xdo("mousemove", str(int(x)), str(int(y)))
        else:
            raise RuntimeError("no input tool available")

    def click(self, x=None, y=None, button="left", clicks=1, interval=0.05) -> None:
        if x is not None and y is not None:
            self.move(int(x), int(y))
        btn = {"left": 1, "middle": 2, "right": 3}[button]
        if self._pyautogui:
            self._pyautogui.click(button=button, clicks=int(clicks), interval=interval)
        elif self._xdotool:
            for i in range(int(clicks)):
                self._xdo("click", str(btn))
                if i + 1 < clicks:
                    time.sleep(interval)

    def drag(self, x, y, to_x, to_y, button="left", duration=0.3) -> None:
        if self._pyautogui:
            self._pyautogui.moveTo(int(x), int(y))
            self._pyautogui.dragTo(int(to_x), int(to_y), duration=duration, button=button)
            return
        btn = {"left": 1, "middle": 2, "right": 3}[button]
        self._xdo("mousemove", str(int(x)), str(int(y)))
        self._xdo("mousedown", str(btn))
        for px, py in interpolate((x, y), (to_x, to_y), max(6, int(duration * 60))):
            self._xdo("mousemove", str(int(px)), str(int(py)))
            time.sleep(duration / max(6, int(duration * 60)))
        self._xdo("mouseup", str(btn))

    def scroll(self, dx: int, dy: int) -> None:
        if self._pyautogui:
            self._pyautogui.scroll(int(dy))
            if dx:
                self._pyautogui.hscroll(int(dx))
        elif self._xdotool:
            btn = 4 if dy > 0 else 5
            for _ in range(abs(int(dy))):
                self._xdo("click", str(btn))

    def type_text(self, text: str, interval: float = 0.02) -> None:
        if self._pyautogui:
            self._pyautogui.write(text, interval=interval)
        elif self._xdotool:
            self._xdo("type", "--delay", str(int(interval * 1000)), "--", text)

    def press(self, combo: str) -> None:
        keys = split_keys(combo)
        if self._pyautogui:
            self._pyautogui.hotkey(*keys)
        elif self._xdotool:
            self._xdo("key", "+".join(keys))

    def idle_seconds(self) -> float:
        if self._xdotool:
            try:
                return float(self._xdo("getmouselocation").strip() and 0.0)
            except Exception:
                return 0.0
        return 0.0
