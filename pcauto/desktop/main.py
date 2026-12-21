"""``PCAuto.exe`` - the desktop application.

Start order:

1. load config, pick the input backend, create the screen capture source,
2. build the safety guard, executor, agent and connection hub,
3. start the HTTP/WebSocket server in a background thread,
4. start the frame stream (only sends while a remote is watching),
5. run the overlay HUD on the main thread (Tk requires it).

Without a display (``--headless``) the process simply serves and waits.
"""
from __future__ import annotations

import argparse
import logging
import os
import signal
import sys
import threading
import time

from pcauto import __version__
from pcauto.config import Config
from pcauto.core.agent import Agent
from pcauto.core.backend import get_backend
from pcauto.core.capture import ScreenCapture
from pcauto.core.executor import Executor
from pcauto.core.hud import Hud, NullHud
from pcauto.core.llm import LLMClient, LLMConfig
from pcauto.core.safety import Guard
from pcauto.core.script import load as load_script
from pcauto.logging_setup import setup as setup_logging
from pcauto.server.app import Runtime, build_stream, serve
from pcauto.server.hub import Hub

log = logging.getLogger("pcauto")


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(prog="PCAuto", description="PC Auto - control this computer with voice, text, video or scripts.")
    parser.add_argument("--host", default=None, help="bind address (default 0.0.0.0)")
    parser.add_argument("--port", type=int, default=None, help="listen port (default 8765)")
    parser.add_argument("--guard", choices=["auto", "confirm", "strict", "dry"], default=None,
                        help="safety mode: auto approves, confirm asks, strict asks for everything")
    parser.add_argument("--headless", action="store_true", help="no overlay window")
    parser.add_argument("--console", dest="console", action="store_true", default=None,
                        help="interactive console (default when a terminal is attached)")
    parser.add_argument("--no-console", dest="console", action="store_false",
                        help="never read commands from stdin")
    parser.add_argument("--no-server", action="store_true", help="run only local tasks, no network")
    parser.add_argument("--dry-run", action="store_true", help="do not touch the real mouse/keyboard")
    parser.add_argument("--prompt", default=None, help="run a task immediately")
    parser.add_argument("--script", default=None, help="run a .pcascript file immediately")
    parser.add_argument("--fps", type=float, default=None, help="stream frames per second")
    parser.add_argument("--quality", type=int, default=None, help="JPEG quality 30-95")
    parser.add_argument("--model", default=None, help="vision model name (OpenAI compatible)")
    parser.add_argument("--base-url", default=None, help="LLM base URL, e.g. http://localhost:11434/v1")
    parser.add_argument("--code", default=None, help="fixed pairing code")
    parser.add_argument("--allow-shell", action="store_true",
                        help="let AI plugins run local commands")
    parser.add_argument("--no-update-check", dest="update_check", action="store_false",
                        help="skip the startup update check")
    parser.add_argument("--log-level", default="INFO")
    parser.add_argument("--version", action="version", version=f"PC Auto {__version__}")
    return parser.parse_args(argv)


def build_runtime(args: argparse.Namespace) -> tuple[Runtime, object, object]:
    config = Config.load()
    if args.host:
        config.host = args.host
    if args.port:
        config.port = args.port
    if args.guard:
        config.guard_mode = args.guard
    if args.fps:
        config.fps = args.fps
    if args.quality:
        config.quality = args.quality
    if args.code:
        config.pairing_code = args.code
    if getattr(args, "allow_shell", False):
        config.allow_shell = True
    if args.model:
        config.llm_model = args.model
    if args.base_url:
        config.llm_base_url = args.base_url
    if args.dry_run:
        config.guard_mode = "dry"

    backend = get_backend("dry" if args.dry_run else None)
    capture = ScreenCapture()
    width, height = capture.size()

    use_hud = not args.headless
    hud = Hud(width=width, height=height) if use_hud else NullHud()

    hub = Hub(config)
    guard = Guard(mode=config.guard_mode, timeout=config.approval_timeout, emit=hub.emit)

    def emit(message: dict) -> None:
        hub.emit(message)
        if message.get("t") == "state":
            hud.set_state(str(message.get("state", "")))
        elif message.get("t") == "log" and message.get("level") in {"info", "warn", "error"}:
            hud.status(str(message.get("text", ""))[:120])

    executor = Executor(backend, guard, emit=emit, hud=hud, capture=capture,
                        speed=config.cursor_speed, respect_user_input=config.respect_user_input)

    llm_config = LLMConfig.from_env()
    if config.llm_model:
        llm_config.model = config.llm_model
    if config.llm_base_url:
        llm_config.base_url = config.llm_base_url.rstrip("/")
    agent = Agent(capture, executor, guard, llm=LLMClient(llm_config), emit=emit,
                  max_steps=config.max_steps)

    runtime = Runtime(config, hub, agent, executor, capture, hud)
    stream = build_stream(runtime)
    hub.bind(agent, executor, hud)
    hud.set_callbacks(stop=agent.stop, pause=agent.pause)
    return runtime, stream, hud


def start_update_check(runtime) -> None:
    """Look for a newer build in the background and tell the user about it."""

    def worker() -> None:
        from pcauto.core import update as update_mod

        result = update_mod.check()
        if not result.get("ok"):
            log.debug("update check failed: %s", result.get("error"))
            return
        if not result.get("update_available"):
            return

        log.warning("PC Auto %s is available (you have %s) - 'update apply' in the console "
                    "or Update in the app", result.get("latest"), result.get("current"))
        runtime.hub.emit({"t": "log", "level": "warn",
                          "text": f"update available: {result.get('latest')} "
                                  f"(running {result.get('current')})"})

    threading.Thread(target=worker, name="pcauto-update", daemon=True).start()


def banner(config: Config, hub: Hub) -> str:
    info = hub.pair_info()
    addresses = info["addresses"]
    primary = addresses[0] if addresses else "127.0.0.1"
    scheme = "https" if info["tls"] else "http"
    lines = [
        "",
        "  PC Auto " + __version__ + " - control this PC with your voice, text, video or a script",
        "  " + "-" * 66,
        f"  Pairing code : {info['code']}",
        f"  Console      : {scheme}://{primary}:{config.port}/",
    ]
    for extra in addresses[1:4]:
        lines.append(f"  Also         : {scheme}://{extra}:{config.port}/")
    lines.append(f"  Guard mode   : {config.guard_mode}   FPS: {config.fps}   Quality: {config.quality}")
    lines.append("  Press Ctrl+C or the on-screen STOP button to quit.")
    lines.append("")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    setup_logging(args.log_level)
    runtime, stream, hud = build_runtime(args)
    config = runtime.config

    if not args.no_server:
        serve(runtime, block=False)
        time.sleep(0.6)
        print(banner(config, runtime.hub), flush=True)

    if not isinstance(hud, NullHud):
        if hud.start():
            hud.status(f"ready - pairing code {runtime.hub.pairing_code}")
    stream.start()

    if args.script:
        script = load_script(args.script)
        runtime.agent.submit(script.name, source="script", steps=script.steps)
    if args.prompt:
        runtime.agent.submit(args.prompt, source="prompt")

    stopping = threading.Event()

    def shutdown(*_args) -> None:
        if stopping.is_set():
            return
        stopping.set()
        log.info("shutting down")
        runtime.agent.stop()
        stream.stop()
        hud.stop()

    for sig in (signal.SIGINT, signal.SIGTERM):
        try:
            signal.signal(sig, shutdown)
        except Exception:
            pass

    if args.update_check:
        start_update_check(runtime)

    want_console = args.console if args.console is not None else sys.stdin.isatty()
    if want_console:
        from pcauto.desktop.console import Console

        Console(runtime, stream, on_quit=shutdown).start()
        print("  Type 'help' for the console commands.\n", flush=True)

    try:
        if isinstance(hud, Hud):
            hud.run()          # blocks until the window closes
        else:
            while not stopping.is_set():
                time.sleep(0.5)
    except KeyboardInterrupt:
        pass
    finally:
        shutdown()
        if runtime.capture:
            runtime.capture.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
