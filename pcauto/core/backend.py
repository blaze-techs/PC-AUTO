"""Platform input backends.

The agent never touches ``ctypes``/``pyautogui`` directly; it talks to a
:class:`Backend`.  That keeps the loop testable on Linux CI (``DryRunBackend``)
while production Windows builds use real ``SendInput`` calls.
"""
from __future__ import annotations

import abc
import logging
import os
import shutil
import subprocess
import sys
import time
from typing import Any

log = logging.getLogger(__name__)


class Backend(abc.ABC):
    """Minimal surface needed to drive a desktop."""

    name = "abstract"
    supports_input = True

    @abc.abstractmethod
    def screen_size(self) -> tuple[int, int]: ...

    @abc.abstractmethod
    def cursor_pos(self) -> tuple[int, int]: ...

    @abc.abstractmethod
    def move(self, x: int, y: int, duration: float = 0.0) -> None: ...

    @abc.abstractmethod
    def click(self, x: int | None, y: int | None, button: str = "left", clicks: int = 1,
              interval: float = 0.05) -> None: ...

    @abc.abstractmethod
    def drag(self, x: int, y: int, to_x: int, to_y: int, button: str = "left",
             duration: float = 0.3) -> None: ...

    @abc.abstractmethod
    def scroll(self, dx: int, dy: int) -> None: ...

    @abc.abstractmethod
    def type_text(self, text: str, interval: float = 0.02) -> None: ...

    @abc.abstractmethod
    def press(self, combo: str) -> None: ...

    # ------------------------------------------------------------- OS helpers
    def open_target(self, target: str) -> str:
        """Open an app / file / URL and return a short status string."""
        target = target.strip()
        if not target:
            raise ValueError("empty target")
        if sys.platform.startswith("win"):
            os.startfile(target)  # type: ignore[attr-defined]
        elif sys.platform == "darwin":
            subprocess.Popen(["open", target], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        else:
            opener = "xdg-open" if shutil.which("xdg-open") else None
            if opener and ("://" in target or os.path.exists(os.path.expanduser(target))):
                subprocess.Popen([opener, target], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            else:
                subprocess.Popen([target], shell=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        return f"opened {target}"

    def run_shell(self, command: str, cwd: str | None = None, timeout: float = 120.0) -> str:
        proc = subprocess.run(command, shell=True, cwd=cwd, capture_output=True, text=True, timeout=timeout)
        out = (proc.stdout or "") + (proc.stderr or "")
        return out.strip()[:2000] or f"exit code {proc.returncode}"

    def idle_seconds(self) -> float:
        """Seconds since the last *human* input, used for takeover detection."""
        return 0.0

    def close(self) -> None:  # pragma: no cover - lifecycle hook
        pass


class DryRunBackend(Backend):
    """Records actions instead of performing them (headless CI / dev)."""

    name = "dry-run"
    supports_input = False

    def __init__(self, size: tuple[int, int] = (1920, 1080)) -> None:
        self._size = size
        self._pos = (0, 0)
        self.calls: list[tuple[str, dict[str, Any]]] = []

    def _log(self, what: str, **kw: Any) -> None:
        self.calls.append((what, kw))
        log.info("[dry-run] %s %s", what, kw)

    def screen_size(self) -> tuple[int, int]:
        return self._size

    def cursor_pos(self) -> tuple[int, int]:
        return self._pos

    def move(self, x: int, y: int, duration: float = 0.0) -> None:
        self._pos = (x, y)
        self._log("move", x=x, y=y, duration=duration)

    def click(self, x, y, button="left", clicks=1, interval=0.05) -> None:
        if x is not None and y is not None:
            self._pos = (int(x), int(y))
        self._log("click", x=x, y=y, button=button, clicks=clicks)

    def drag(self, x, y, to_x, to_y, button="left", duration=0.3) -> None:
        self._log("drag", x=x, y=y, to_x=to_x, to_y=to_y)

    def scroll(self, dx: int, dy: int) -> None:
        self._log("scroll", dx=dx, dy=dy)

    def type_text(self, text: str, interval: float = 0.02) -> None:
        self._log("type", text=text[:80])

    def press(self, combo: str) -> None:
        self._log("press", combo=combo)

    def open_target(self, target: str) -> str:
        self._log("open", target=target)
        return f"opened {target}"

    def run_shell(self, command: str, cwd: str | None = None, timeout: float = 120.0) -> str:
        self._log("shell", command=command)
        return "(dry-run) not executed"


def get_backend(force: str | None = None) -> Backend:
    """Pick the best backend for this machine."""
    choice = (force or os.environ.get("PCAUTO_BACKEND") or "").lower()
    if choice in {"dry", "dryrun", "dry-run", "none"}:
        return DryRunBackend()
    if choice == "x11":
        from pcauto.core.x11_backend import X11Backend

        return X11Backend()

    if sys.platform.startswith("win") or choice == "windows":
        try:
            from pcauto.core.win_backend import WindowsBackend

            return WindowsBackend()
        except Exception as exc:  # pragma: no cover - only on odd Windows setups
            log.warning("Windows backend unavailable (%s); falling back to dry-run", exc)
            return DryRunBackend()

    try:
        from pcauto.core.x11_backend import X11Backend

        backend = X11Backend()
        if backend.available:
            return backend
    except Exception:  # pragma: no cover
        pass
    log.info("no display backend available, using dry-run")
    return DryRunBackend()


def interpolate(start: tuple[float, float], end: tuple[float, float], steps: int):
    sx, sy = start
    ex, ey = end
    for i in range(1, steps + 1):
        t = i / steps
        yield sx + (ex - sx) * t, sy + (ey - sy) * t


def sleep_until(t0: float, duration: float) -> None:
    remaining = duration - (time.perf_counter() - t0)
    if remaining > 0:
        time.sleep(remaining)
