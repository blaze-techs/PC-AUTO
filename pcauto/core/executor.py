"""Action executor: turns :class:`Action` objects into real desktop effects."""
from __future__ import annotations

import logging
import os
import shutil
import threading
import time
from typing import Callable

from pcauto.core.actions import Action
from pcauto.core.backend import Backend
from pcauto.core.gamepad import PadProfile, get_gamepad
from pcauto.core.safety import Guard

log = logging.getLogger(__name__)


class ActionError(RuntimeError):
    pass


class Executor:
    """Serialises actions, enforces safety and reports progress."""

    def __init__(self, backend: Backend, guard: Guard | None = None,
                 emit: Callable[[dict], None] | None = None,
                 hud=None, capture=None, speed: float = 1.0,
                 respect_user_input: bool = True, gamepad=None) -> None:
        self.backend = backend
        self.guard = guard or Guard()
        self.emit = emit or (lambda _m: None)
        self.hud = hud
        self.capture = capture
        self.speed = max(0.1, speed)
        self.respect_user_input = respect_user_input
        self._gamepad = gamepad
        self._camera = None
        self.camera_dir = None
        self._lock = threading.Lock()
        self.cancelled = threading.Event()
        self.paused = threading.Event()
        self.screenshots_dir = os.path.join(os.path.expanduser("~"), ".pcauto", "screenshots")
        os.makedirs(self.screenshots_dir, exist_ok=True)

    # ------------------------------------------------------------------ public
    def execute(self, action: Action) -> str:
        with self._lock:
            if self.cancelled.is_set():
                raise ActionError("execution cancelled")
            while self.paused.is_set() and not self.cancelled.is_set():
                time.sleep(0.1)
            if self.cancelled.is_set():
                raise ActionError("execution cancelled")

            decision = self.guard.check(action)
            if decision.blocked:
                self.emit({"t": "log", "level": "error",
                           "text": f"blocked: {action.describe()} - {decision.reason}"})
                raise ActionError(f"blocked by safety policy: {decision.reason}")
            if decision.level == "confirm":
                self.emit({"t": "log", "level": "warn",
                           "text": f"approval needed: {action.describe()} - {decision.reason}"})
                if not self.guard.request(action, decision.reason):
                    raise ActionError("action denied by operator")

            self._wait_for_human_idle()
            started = time.perf_counter()
            try:
                result = self._dispatch(action)
            finally:
                self.emit({"t": "log", "level": "debug",
                           "text": f"{action.describe()} ({1000 * (time.perf_counter() - started):.0f} ms)"})
            return result

    def stop(self) -> None:
        self.cancelled.set()

    def reset(self) -> None:
        self.cancelled.clear()

    # ----------------------------------------------------------------- private
    def _wait_for_human_idle(self, threshold: float = 0.35, max_wait: float = 3.0) -> None:
        """Skydive gives the human priority: never fight the mouse."""
        if not self.respect_user_input:
            return
        deadline = time.time() + max_wait
        while time.time() < deadline and not self.cancelled.is_set():
            try:
                idle = self.backend.idle_seconds()
            except Exception:
                return
            if idle >= threshold or idle == 0.0:
                return
            time.sleep(0.05)

    def _scaled(self, seconds: float) -> float:
        return max(0.0, seconds / self.speed)

    def _dispatch(self, action: Action) -> str:
        t, p = action.type, action.params
        b = self.backend

        if t == "move":
            b.move(int(p["x"]), int(p["y"]), self._scaled(float(p.get("duration", 0.15))))
            return f"moved to {p['x']},{p['y']}"

        if t == "click":
            x, y = p.get("x"), p.get("y")
            b.click(int(x) if x is not None else None, int(y) if y is not None else None,
                    button=p.get("button", "left"), clicks=int(p.get("clicks", 1)),
                    interval=self._scaled(float(p.get("interval", 0.05))))
            return f"clicked {p.get('button', 'left')} at {x},{y}"

        if t == "drag":
            b.drag(int(p["x"]), int(p["y"]), int(p["to_x"]), int(p["to_y"]),
                   button=p.get("button", "left"), duration=self._scaled(float(p.get("duration", 0.3))))
            return "dragged"

        if t == "scroll":
            b.scroll(int(p.get("dx", 0)), int(p.get("dy", 0)))
            return f"scrolled {p.get('dx', 0)},{p.get('dy', 0)}"

        if t == "type":
            b.type_text(str(p["text"]), interval=self._scaled(float(p.get("interval", 0.02))))
            return f"typed {len(str(p['text']))} chars"

        if t == "key":
            b.press(str(p["keys"]))
            return f"pressed {p['keys']}"

        if t == "wait":
            seconds = float(p.get("seconds", 1))
            end = time.time() + seconds
            while time.time() < end and not self.cancelled.is_set():
                time.sleep(min(0.1, max(0.0, end - time.time())))
            return f"waited {seconds}s"

        if t == "open":
            return b.open_target(str(p["target"]))

        if t == "shell":
            return b.run_shell(str(p["command"]), cwd=p.get("cwd"), timeout=float(p.get("timeout", 120)))

        if t == "annotate":
            shape = p.get("shape") or {}
            if self.hud:
                self.hud.annotate(shape)
            return f"annotated {shape.get('kind', 'shape')}"

        if t == "speak":
            self._speak(str(p["text"]))
            return "spoke"

        if t == "ask":
            self.emit({"t": "log", "level": "info", "text": f"QUESTION: {p['text']}"})
            if self.hud:
                self.hud.status(str(p["text"]))
            return "asked"

        if t == "screenshot":
            return self._screenshot()

        if t == "pad_button":
            return self.pad.button(str(p["button"]), bool(p.get("pressed", True)))

        if t == "pad_dpad":
            return self.pad.dpad(str(p.get("direction", "none")))

        if t == "pad_stick":
            return self.pad.stick(str(p.get("stick", "left")), float(p.get("x", 0)), float(p.get("y", 0)))

        if t == "pad_trigger":
            return self.pad.trigger(str(p.get("trigger", "lt")), float(p.get("value", 1)))

        if t == "pad_profile":
            if str(p.get("action", "")).lower() == "clear":
                return self.pad.clear_profile()
            if p.get("text"):
                return self.pad.apply_profile(PadProfile.from_vcd(str(p["text"])))
            path = os.path.expanduser(str(p.get("path", "")))
            if not os.path.isfile(path):
                raise ActionError(f"pad profile not found: {path}")
            return self.pad.apply_profile(PadProfile.load(path))

        if t == "pad_reset":
            return self.pad.reset()

        if t == "power":
            from pcauto.core import power as power_mod

            name = str(p.get("name", "sleep")).lower()
            if name in {"wake", "wol"}:
                mac = str(p.get("mac", "") or (power_mod.status().macs or [""])[0])
                return power_mod.wake(mac)
            return power_mod.run(name, int(p.get("delay", 0) or 0))

        if t == "camera":
            action = str(p.get("action", "snapshot")).lower()
            camera = self.camera
            if camera is None:
                raise ActionError("no phone camera is connected")
            if action == "snapshot":
                return f"camera snapshot {camera.save_snapshot()}"
            if action == "record":
                camera.start_recording()
                return "camera recording"
            return f"camera clip {camera.stop_recording(self._camera_clip_path())}"

        if t == "finish":
            return f"finished: {p.get('summary', '')}"

        raise ActionError(f"unsupported action {t}")

    def _camera_clip_path(self):
        import pathlib
        import time

        return pathlib.Path(self.camera_dir or pathlib.Path.cwd()) / f"camera-clip-{int(time.time())}.gif"

    @property
    def camera(self):
        return getattr(self, "_camera", None)

    @camera.setter
    def camera(self, value) -> None:
        self._camera = value

    @property
    def pad(self):
        if self._gamepad is None:
            self._gamepad = get_gamepad()
        return self._gamepad

    def _screenshot(self) -> str:
        if not self.capture:
            raise ActionError("screenshot requires a capture source")
        name = time.strftime("shot-%Y%m%d-%H%M%S.jpg")
        path = os.path.join(self.screenshots_dir, name)
        self.capture.grab().save(path, "JPEG", quality=85)
        return path

    def _speak(self, text: str) -> None:
        """Best-effort TTS; silently skipped when no engine is installed."""
        try:
            import pyttsx3  # type: ignore

            engine = pyttsx3.init()
            engine.say(text)
            engine.runAndWait()
            return
        except Exception:
            pass
        if shutil.which("espeak"):
            os.system(f'espeak {text!r} >/dev/null 2>&1 &')
            return
        log.info("TTS unavailable, text was: %s", text)
        self.emit({"t": "log", "level": "info", "text": f"(voice) {text}"})
