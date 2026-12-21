"""``VirtualController.exe`` - isolated input-injection service.

Why a second process?  In the Skydive-style design the piece that actually
moves the cursor is separated from the piece that talks to the network and the
model.  That gives three practical wins:

* the network-facing code can run without input privileges,
* input can be driven by *any* local tool (phone bridge, CI, other apps) over a
  tiny JSON-lines socket, and
* a crash in the agent cannot leave a stuck mouse button behind, because this
  process owns the button state and releases it on shutdown.

Usage::

    VirtualController.exe --port 47801 --token-file %USERPROFILE%\\.pcauto\\vcontroller.token
    VirtualController.exe --once "{\\"op\\":\\"click\\",\\"x\\":100,\\"y\\":200}"

Protocol: one JSON object per line, response ``{"ok":true,...}`` per line.
Operations: move, click, drag, scroll, type, key, screenshot, cursor, status, quit.
"""
from __future__ import annotations

import argparse
import json
import logging
import os
import secrets
import socketserver
import sys
import threading
import time
from pathlib import Path

from pcauto import __version__
from pcauto.core.actions import Action
from pcauto.core.backend import get_backend
from pcauto.core.capture import ScreenCapture
from pcauto.core.executor import ActionError, Executor
from pcauto.core.safety import Guard
from pcauto.logging_setup import setup as setup_logging

log = logging.getLogger("pcauto.vcontroller")

DEFAULT_PORT = 47801


def token_path() -> Path:
    return Path(os.environ.get("PCAUTO_HOME") or (Path.home() / ".pcauto")) / "vcontroller.token"


def ensure_token() -> str:
    path = token_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists():
        return path.read_text(encoding="utf-8").strip()
    token = secrets.token_urlsafe(24)
    path.write_text(token, encoding="utf-8")
    try:
        os.chmod(path, 0o600)
    except OSError:
        pass
    return token


def action_from_op(payload: dict) -> Action:
    op = str(payload.get("op", payload.get("type", ""))).lower()
    mapping = {
        "move": "move", "mousemove": "move",
        "click": "click", "doubleclick": "click", "rightclick": "click",
        "drag": "drag", "scroll": "scroll", "type": "type", "text": "type",
        "key": "key", "press": "key", "wait": "wait", "open": "open",
        "shell": "shell", "annotate": "annotate", "speak": "speak",
        "screenshot": "screenshot", "finish": "finish",
        "pad": "pad_button", "pad_button": "pad_button", "pad_press": "pad_button",
        "pad_dpad": "pad_dpad", "pad_stick": "pad_stick", "pad_trigger": "pad_trigger",
        "pad_profile": "pad_profile", "pad_reset": "pad_reset",
    }
    if op not in mapping:
        raise ValueError(f"unknown op {op!r}")
    data = {k: v for k, v in payload.items() if k not in {"op", "token"}}
    if op == "doubleclick":
        data["clicks"] = 2
    if op == "rightclick":
        data["button"] = "right"
    return Action.from_dict({"type": mapping[op], **data})


class Controller:
    def __init__(self, guard_mode: str = "auto", allow_shell: bool = False) -> None:
        self.backend = get_backend()
        self.capture = ScreenCapture()
        self.guard = Guard(mode=guard_mode)
        self.executor = Executor(self.backend, self.guard, emit=lambda _m: None,
                                 capture=self.capture, respect_user_input=False)
        self.allow_shell = allow_shell
        self._held_buttons: set[str] = set()
        self.started = time.time()

    def handle(self, payload: dict) -> dict:
        op = str(payload.get("op", payload.get("type", ""))).lower()
        if op == "status":
            return {"ok": True, "version": __version__, "backend": self.backend.name,
                    "screen": self.backend.screen_size(), "cursor": self.backend.cursor_pos(),
                    "uptime": round(time.time() - self.started, 1)}
        if op == "cursor":
            x, y = self.backend.cursor_pos()
            return {"ok": True, "x": x, "y": y}
        if op == "quit":
            return {"ok": True, "quit": True}
        if op == "pad_status":
            return {"ok": True, **self.executor.pad.status()}
        if op == "shell" and not self.allow_shell:
            return {"ok": False, "error": "shell is disabled; start with --allow-shell"}
        try:
            action = action_from_op(payload)
            result = self.executor.execute(action)
            return {"ok": True, "result": result}
        except (ActionError, ValueError) as exc:
            return {"ok": False, "error": str(exc)}
        except Exception as exc:  # pragma: no cover
            log.exception("operation failed")
            return {"ok": False, "error": str(exc)}

    def release_all(self) -> None:
        """Best effort: never leave a button pressed, including on the virtual pad."""
        try:
            self.executor.pad.reset()
        except Exception:
            pass
        try:
            for button in list(self._held_buttons):
                self.backend.click(None, None, button=button)
            self._held_buttons.clear()
        except Exception:
            pass


class Handler(socketserver.StreamRequestHandler):
    def handle(self) -> None:
        controller: Controller = self.server.controller  # type: ignore[attr-defined]
        token: str = self.server.token  # type: ignore[attr-defined]
        authenticated = False
        while True:
            line = self.rfile.readline()
            if not line:
                return
            try:
                payload = json.loads(line.decode("utf-8", "replace"))
            except json.JSONDecodeError:
                self.wfile.write(b'{"ok":false,"error":"bad json"}\n')
                continue
            if not authenticated:
                if not secrets.compare_digest(str(payload.get("token", "")), token):
                    self.wfile.write(b'{"ok":false,"error":"unauthorized"}\n')
                    return
                authenticated = True
            response = controller.handle(payload)
            self.wfile.write((json.dumps(response) + "\n").encode())
            self.wfile.flush()
            if response.get("quit"):
                threading.Thread(target=self.server.shutdown, daemon=True).start()
                return


class Server(socketserver.ThreadingTCPServer):
    allow_reuse_address = True
    daemon_threads = True


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="VirtualController", description="PC Auto input-injection service")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=DEFAULT_PORT)
    parser.add_argument("--guard", choices=["auto", "confirm", "strict", "dry"], default="auto")
    parser.add_argument("--allow-shell", action="store_true")
    parser.add_argument("--once", default=None, help="execute a single JSON operation and exit")
    parser.add_argument("--log-level", default="INFO")
    args = parser.parse_args(argv)
    setup_logging(args.log_level)
    token = ensure_token()
    controller = Controller(args.guard, args.allow_shell)

    if args.once:
        payload = json.loads(args.once)
        payload.setdefault("token", token)
        print(json.dumps(controller.handle(payload)))
        return 0

    server = Server((args.host, args.port), Handler)
    server.controller = controller  # type: ignore[attr-defined]
    server.token = token          # type: ignore[attr-defined]
    print(f"VirtualController {__version__} on {args.host}:{args.port} "
          f"(backend={controller.backend.name}, token={token_path()})", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        controller.release_all()
        server.server_close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
