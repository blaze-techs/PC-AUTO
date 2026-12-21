"""``pcauto`` command line: serve, run a prompt, play a script, pair devices."""

from __future__ import annotations

import argparse
import json
import sys
import time

from pcauto import __version__
from pcauto.config import Config
from pcauto.logging_setup import setup as setup_logging


def cmd_serve(args) -> int:
    from pcauto.desktop.main import main as desktop_main

    argv = ["--log-level", args.log_level]
    for flag in ("host", "port", "guard", "model", "base_url", "code"):
        value = getattr(args, flag, None)
        if value:
            argv += [f"--{flag.replace('_', '-')}", str(value)]
    if args.headless:
        argv.append("--headless")
    if args.dry_run:
        argv.append("--dry-run")
    return desktop_main(argv)


def cmd_run(args) -> int:
    from pcauto.core.agent import Agent
    from pcauto.core.backend import get_backend
    from pcauto.core.capture import ScreenCapture
    from pcauto.core.executor import Executor
    from pcauto.core.llm import LLMClient
    from pcauto.core.safety import Guard

    config = Config.load()
    capture = ScreenCapture()
    guard = Guard(mode="dry" if args.dry_run else config.guard_mode,
                  emit=lambda m: print(f"[{m.get('level', 'info')}] {m.get('text', '')}"))
    executor = Executor(get_backend("dry" if args.dry_run else None), guard, capture=capture)
    agent = Agent(capture, executor, guard, llm=LLMClient())
    task = agent.run_blocking(" ".join(args.prompt), source="prompt")
    print(json.dumps({"status": task.status, "summary": task.summary, "steps": task.steps}, indent=2))
    return 0 if task.status == "done" else 1


def cmd_script(args) -> int:
    from pcauto.desktop.tinytask import main as tinytask_main

    argv = ["run", args.file]
    if args.dry_run:
        argv.append("--dry-run")
    if args.yes:
        argv.append("--yes")
    return tinytask_main(argv)


def cmd_record(args) -> int:
    from pcauto.desktop.tinytask import main as tinytask_main

    return tinytask_main(["record", args.file, "--seconds", str(args.seconds)])


def cmd_pair(args) -> int:
    import urllib.request

    config = Config.load()
    url = f"http://{args.host or '127.0.0.1'}:{config.port}/api/pair"
    body = json.dumps({"code": args.code, "client": args.client}).encode()
    request = urllib.request.Request(url, data=body, method="POST",
                                     headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(request, timeout=10) as response:
            data = json.loads(response.read().decode())
    except Exception as exc:
        print(f"pairing failed: {exc}", file=sys.stderr)
        return 1
    print(json.dumps(data, indent=2))
    return 0


def cmd_devices(args) -> int:
    config = Config.load()
    tokens = config.load_tokens()
    if args.revoke:
        if config.load_tokens().pop(args.revoke, None) is not None:
            config.save_tokens(tokens)
            print("revoked")
            return 0
        print("token not found", file=sys.stderr)
        return 1
    if not tokens:
        print("no paired devices")
        return 0
    for token, meta in tokens.items():
        created = time.strftime("%Y-%m-%d %H:%M", time.localtime(meta.get("created", 0)))
        print(f"{token[:12]}...  {meta.get('client', '?'):<12} {created}")
    return 0


def cmd_info(args) -> int:
    config = Config.load()
    print(json.dumps({
        "version": __version__,
        "home": str(config.path.parent),
        "port": config.port,
        "urls": [config.url(host) for host in config.lan_addresses()],
        "guard": config.guard_mode,
        "paired_devices": len(config.load_tokens()),
        "llm_configured": bool(LLM_key()),
    }, indent=2))
    return 0


def LLM_key() -> str:
    import os

    return os.environ.get("PCAUTO_LLM_API_KEY") or os.environ.get("OPENAI_API_KEY", "")


def cmd_doctor(args) -> int:
    import shutil
    import sys as _sys

    from pcauto.core.llm import LLMConfig

    checks = []
    checks.append(("python", _sys.version.split()[0], True))
    for module in ("fastapi", "uvicorn", "mss", "PIL"):
        try:
            __import__(module)
            checks.append((module, "ok", True))
        except Exception as exc:
            checks.append((module, str(exc), False))
    for module, label in (("vgamepad", "pad vigem"), ("pyvjoy", "pad vjoy")):
        try:
            __import__(module)
            checks.append((label, "ok", True))
        except Exception:
            checks.append((label, "not installed (optional)", False))
    for tool in ("ffmpeg", "tesseract", "xdotool"):
        path = shutil.which(tool)
        checks.append((tool, path or "missing (optional)", bool(path)))
    llm = LLMConfig.from_env()
    checks.append(("llm key", "configured" if llm.enabled else "missing (offline planner only)", llm.enabled))
    try:
        from pcauto.core.capture import ScreenCapture

        capture = ScreenCapture()
        size = capture.size()
        checks.append(("screen", f"{size[0]}x{size[1]}", size[0] > 0))
    except Exception as exc:
        checks.append(("screen", str(exc), False))
    width = max(len(name) for name, _, _ in checks)
    ok = True
    for name, detail, passed in checks:
        ok = ok and passed
        print(f"{'PASS' if passed else 'FAIL'}  {name:<{width}}  {detail}")
    return 0 if ok else 1


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="pcauto", description=f"PC Auto {__version__}")
    parser.add_argument("--log-level", default="INFO")
    sub = parser.add_subparsers(dest="command", required=True)

    serve = sub.add_parser("serve", help="start the desktop app and relay server")
    serve.add_argument("--host")
    serve.add_argument("--port", type=int)
    serve.add_argument("--guard", choices=["auto", "confirm", "strict", "dry"])
    serve.add_argument("--model")
    serve.add_argument("--base-url")
    serve.add_argument("--code")
    serve.add_argument("--headless", action="store_true")
    serve.add_argument("--dry-run", action="store_true")
    serve.set_defaults(func=cmd_serve)

    run = sub.add_parser("run", help="run one prompt and exit")
    run.add_argument("prompt", nargs="+")
    run.add_argument("--dry-run", action="store_true")
    run.set_defaults(func=cmd_run)

    script = sub.add_parser("script", help="play a .pcascript file")
    script.add_argument("file")
    script.add_argument("--dry-run", action="store_true")
    script.add_argument("--yes", action="store_true")
    script.set_defaults(func=cmd_script)

    record = sub.add_parser("record", help="record input into a script")
    record.add_argument("file")
    record.add_argument("--seconds", type=float, default=60)
    record.set_defaults(func=cmd_record)

    pair = sub.add_parser("pair", help="pair a client with a running server")
    pair.add_argument("code")
    pair.add_argument("--host")
    pair.add_argument("--client", default="cli")
    pair.set_defaults(func=cmd_pair)

    devices = sub.add_parser("devices", help="list or revoke paired devices")
    devices.add_argument("--revoke", default=None)
    devices.set_defaults(func=cmd_devices)

    info = sub.add_parser("info", help="show configuration and URLs")
    info.set_defaults(func=cmd_info)

    doctor = sub.add_parser("doctor", help="check the environment")
    doctor.set_defaults(func=cmd_doctor)

    args = parser.parse_args(argv)
    setup_logging(args.log_level)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
