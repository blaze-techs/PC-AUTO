"""Real Windows input backend built on ``SendInput`` via ctypes.

No third-party dependency is required, which matters for the packaged
``PCAuto.exe``: pyautogui drags in a lot of weight and cannot inject into some
elevated windows.
"""
from __future__ import annotations

import ctypes
import ctypes.wintypes as wt
import time
from typing import Any

from pcauto.core.actions import split_keys
from pcauto.core.backend import Backend, interpolate

user32 = ctypes.WinDLL("user32", use_last_error=True)

INPUT_MOUSE = 0
INPUT_KEYBOARD = 1

MOUSEEVENTF_MOVE = 0x0001
MOUSEEVENTF_LEFTDOWN = 0x0002
MOUSEEVENTF_LEFTUP = 0x0004
MOUSEEVENTF_RIGHTDOWN = 0x0008
MOUSEEVENTF_RIGHTUP = 0x0010
MOUSEEVENTF_MIDDLEDOWN = 0x0020
MOUSEEVENTF_MIDDLEUP = 0x0040
MOUSEEVENTF_WHEEL = 0x0800
MOUSEEVENTF_HWHEEL = 0x1000
MOUSEEVENTF_ABSOLUTE = 0x8000
MOUSEEVENTF_VIRTUALDESK = 0x4000

KEYEVENTF_KEYUP = 0x0002
KEYEVENTF_UNICODE = 0x0004

WHEEL_DELTA = 120
SM_CXSCREEN = 0
SM_CYSCREEN = 1
SM_XVIRTUALSCREEN = 76
SM_YVIRTUALSCREEN = 77
SM_CXVIRTUALSCREEN = 78
SM_CYVIRTUALSCREEN = 79

# name -> virtual key code
VK = {
    "ctrl": 0x11, "control": 0x11, "shift": 0x10, "alt": 0x12, "win": 0x5B,
    "cmd": 0x5B, "super": 0x5B, "meta": 0x5B, "esc": 0x1B, "escape": 0x1B,
    "enter": 0x0D, "return": 0x0D, "tab": 0x09, "space": 0x20, "backspace": 0x08,
    "delete": 0x2E, "del": 0x2E, "insert": 0x2D, "home": 0x24, "end": 0x23,
    "pageup": 0x21, "pgup": 0x21, "pagedown": 0x22, "pgdn": 0x22,
    "up": 0x26, "down": 0x28, "left": 0x25, "right": 0x27,
    "capslock": 0x14, "printscreen": 0x2C, "pause": 0x13,
    "f1": 0x70, "f2": 0x71, "f3": 0x72, "f4": 0x73, "f5": 0x74, "f6": 0x75,
    "f7": 0x76, "f8": 0x77, "f9": 0x78, "f10": 0x79, "f11": 0x7A, "f12": 0x7B,
}


class MOUSEINPUT(ctypes.Structure):
    _fields_ = [("dx", wt.LONG), ("dy", wt.LONG), ("mouseData", wt.DWORD),
                ("dwFlags", wt.DWORD), ("time", wt.DWORD), ("dwExtraInfo", ctypes.POINTER(wt.ULONG))]


class KEYBDINPUT(ctypes.Structure):
    _fields_ = [("wVk", wt.WORD), ("wScan", wt.WORD), ("dwFlags", wt.DWORD),
                ("time", wt.DWORD), ("dwExtraInfo", ctypes.POINTER(wt.ULONG))]


class HARDWAREINPUT(ctypes.Structure):
    _fields_ = [("uMsg", wt.DWORD), ("wParamL", wt.WORD), ("wParamH", wt.WORD)]


class _INPUTUNION(ctypes.Union):
    _fields_ = [("mi", MOUSEINPUT), ("ki", KEYBDINPUT), ("hi", HARDWAREINPUT)]


class INPUT(ctypes.Structure):
    _anonymous_ = ("u",)
    _fields_ = [("type", wt.DWORD), ("u", _INPUTUNION)]


class LASTINPUTINFO(ctypes.Structure):
    _fields_ = [("cbSize", wt.UINT), ("dwTime", wt.DWORD)]


user32.SendInput.argtypes = (wt.UINT, ctypes.POINTER(INPUT), ctypes.c_int)
user32.SendInput.restype = wt.UINT


class WindowsBackend(Backend):
    name = "windows"
    supports_input = True

    def __init__(self) -> None:
        self._send_input = user32.SendInput
        self._virtual = self._virtual_bounds()

    # ---------------------------------------------------------------- helpers
    @staticmethod
    def _virtual_bounds() -> tuple[int, int, int, int]:
        left = user32.GetSystemMetrics(SM_XVIRTUALSCREEN)
        top = user32.GetSystemMetrics(SM_YVIRTUALSCREEN)
        width = user32.GetSystemMetrics(SM_CXVIRTUALSCREEN)
        height = user32.GetSystemMetrics(SM_CYVIRTUALSCREEN)
        if width <= 0 or height <= 0:
            width = user32.GetSystemMetrics(SM_CXSCREEN)
            height = user32.GetSystemMetrics(SM_CYSCREEN)
            left = top = 0
        return left, top, width, height

    def _emit(self, *inputs: INPUT) -> None:
        array = (INPUT * len(inputs))(*inputs)
        sent = self._send_input(len(inputs), array, ctypes.sizeof(INPUT))
        if sent != len(inputs):
            raise OSError(f"SendInput failed ({sent}/{len(inputs)}), error={ctypes.get_last_error()}")

    def _mouse(self, flags: int, dx: int = 0, dy: int = 0, data: int = 0) -> INPUT:
        return INPUT(type=INPUT_MOUSE, mi=MOUSEINPUT(dx, dy, data, flags, 0, None))

    def _key(self, vk: int, up: bool = False, scan: int = 0, unicode: bool = False) -> INPUT:
        flags = (KEYEVENTF_KEYUP if up else 0) | (KEYEVENTF_UNICODE if unicode else 0)
        return INPUT(type=INPUT_KEYBOARD, ki=KEYBDINPUT(0 if unicode else vk, scan if unicode else 0, flags, 0, None))

    def _normalized(self, x: int, y: int) -> tuple[int, int]:
        left, top, width, height = self._virtual
        nx = int((int(x) - left) * 65535 / max(width - 1, 1))
        ny = int((int(y) - top) * 65535 / max(height - 1, 1))
        return max(0, min(65535, nx)), max(0, min(65535, ny))

    # ------------------------------------------------------------------- API
    def screen_size(self) -> tuple[int, int]:
        self._virtual = self._virtual_bounds()
        return self._virtual[2], self._virtual[3]

    def cursor_pos(self) -> tuple[int, int]:
        pt = wt.POINT()
        user32.GetCursorPos(ctypes.byref(pt))
        return pt.x, pt.y

    def move(self, x: int, y: int, duration: float = 0.0) -> None:
        if duration <= 0.02:
            nx, ny = self._normalized(x, y)
            self._emit(self._mouse(MOUSEEVENTF_MOVE | MOUSEEVENTF_ABSOLUTE | MOUSEEVENTF_VIRTUALDESK, nx, ny))
            return
        start = self.cursor_pos()
        steps = max(6, min(60, int(duration * 90)))
        t0 = time.perf_counter()
        for i, (sx, sy) in enumerate(interpolate(start, (x, y), steps), 1):
            nx, ny = self._normalized(int(sx), int(sy))
            self._emit(self._mouse(MOUSEEVENTF_MOVE | MOUSEEVENTF_ABSOLUTE | MOUSEEVENTF_VIRTUALDESK, nx, ny))
            time.sleep(max(0.0, duration / steps))
        _ = time.perf_counter() - t0

    def click(self, x=None, y=None, button="left", clicks=1, interval=0.05) -> None:
        if x is not None and y is not None:
            self.move(int(x), int(y))
            time.sleep(0.01)
        down, up = {
            "left": (MOUSEEVENTF_LEFTDOWN, MOUSEEVENTF_LEFTUP),
            "right": (MOUSEEVENTF_RIGHTDOWN, MOUSEEVENTF_RIGHTUP),
            "middle": (MOUSEEVENTF_MIDDLEDOWN, MOUSEEVENTF_MIDDLEUP),
        }[button]
        for i in range(max(1, int(clicks))):
            self._emit(self._mouse(down), self._mouse(up))
            if i + 1 < clicks:
                time.sleep(interval)

    def drag(self, x, y, to_x, to_y, button="left", duration=0.3) -> None:
        down, up = {
            "left": (MOUSEEVENTF_LEFTDOWN, MOUSEEVENTF_LEFTUP),
            "right": (MOUSEEVENTF_RIGHTDOWN, MOUSEEVENTF_RIGHTUP),
            "middle": (MOUSEEVENTF_MIDDLEDOWN, MOUSEEVENTF_MIDDLEUP),
        }[button]
        self.move(int(x), int(y))
        time.sleep(0.05)
        self._emit(self._mouse(down))
        steps = max(8, min(60, int(duration * 90)))
        for i, (sx, sy) in enumerate(interpolate((x, y), (to_x, to_y), steps), 1):
            nx, ny = self._normalized(int(sx), int(sy))
            self._emit(self._mouse(MOUSEEVENTF_MOVE | MOUSEEVENTF_ABSOLUTE | MOUSEEVENTF_VIRTUALDESK, nx, ny))
            time.sleep(max(0.0, duration / steps))
        self._emit(self._mouse(up))

    def scroll(self, dx: int, dy: int) -> None:
        if dy:
            self._emit(self._mouse(MOUSEEVENTF_WHEEL, 0, 0, int(dy) * WHEEL_DELTA))
        if dx:
            self._emit(self._mouse(MOUSEEVENTF_HWHEEL, 0, 0, int(dx) * WHEEL_DELTA))

    def type_text(self, text: str, interval: float = 0.02) -> None:
        for ch in text:
            if ch == "\n":
                self._emit(self._key(0x0D), self._key(0x0D, up=True))
            elif ch == "\t":
                self._emit(self._key(0x09), self._key(0x09, up=True))
            else:
                code = ord(ch)
                self._emit(self._key(0, scan=code, unicode=True),
                           self._key(0, up=True, scan=code, unicode=True))
            if interval:
                time.sleep(interval)

    def press(self, combo: str) -> None:
        keys = [VK.get(k, ord(k.upper()) if len(k) == 1 else None) for k in split_keys(combo)]
        vks = [k for k in keys if k]
        if not vks:
            raise ValueError(f"unsupported key combo: {combo}")
        for vk in vks:
            self._emit(self._key(vk))
        for vk in reversed(vks):
            self._emit(self._key(vk, up=True))

    def idle_seconds(self) -> float:
        info = LASTINPUTINFO(cbSize=ctypes.sizeof(LASTINPUTINFO), dwTime=0)
        if not user32.GetLastInputInfo(ctypes.byref(info)):
            return 0.0
        tick = ctypes.windll.kernel32.GetTickCount()
        return max(0.0, (tick - info.dwTime) / 1000.0)

    def open_target(self, target: str) -> str:
        import os
        import subprocess

        target = target.strip()
        if target.startswith(("http://", "https://")):
            os.startfile(target)  # type: ignore[attr-defined]
            return f"opened {target}"
        if os.path.exists(target) or os.path.exists(os.path.expandvars(target)):
            os.startfile(os.path.expandvars(target))  # type: ignore[attr-defined]
            return f"opened {target}"
        # treat as a command line, e.g. "notepad" or "explorer ."
        subprocess.Popen(f'start "" {target}', shell=True)
        return f"started {target}"

    def foreground_window(self) -> dict[str, Any]:
        hwnd = user32.GetForegroundWindow()
        length = user32.GetWindowTextLengthW(hwnd)
        buf = ctypes.create_unicode_buffer(length + 1)
        user32.GetWindowTextW(hwnd, buf, length + 1)
        return {"hwnd": int(hwnd), "title": buf.value}
