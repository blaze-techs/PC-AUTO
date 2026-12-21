"""``TinyTask.exe`` - macro recorder and player for ``.pcascript`` files.

Deliberately tiny and dependency-free, like the classic TinyTask utility: it
records what you do, saves a readable script, and replays it on any machine.

    TinyTask.exe record demo.pcascript --seconds 30
    TinyTask.exe run demo.pcascript --speed 2 --loop 3
    TinyTask.exe convert notes.txt demo.pcascript
    TinyTask.exe show demo.pcascript
"""
from __future__ import annotations

import argparse
import json
import sys
import time

from pcauto import __version__
from pcauto.core.backend import get_backend
from pcauto.core.capture import ScreenCapture
from pcauto.core.executor import Executor
from pcauto.core.safety import Guard
from pcauto.core.script import Recorder, Script, load, parse_text
from pcauto.logging_setup import setup as setup_logging


def cmd_run(args: argparse.Namespace) -> int:
    script = load(args.file)
    if args.speed:
        script.speed = args.speed
    if args.loop:
        script.loop = args.loop
    backend = get_backend("dry" if args.dry_run else None)
    guard = Guard(mode="auto" if args.yes else args.guard, timeout=args.timeout,
                  emit=lambda m: print(f"[{m.get('level', 'info')}] {m.get('text', '')}"))
    executor = Executor(backend, guard, capture=ScreenCapture(), respect_user_input=False,
                        speed=script.speed)
    print(f"TinyTask: running {script.name} ({len(script.steps)} steps, loop {script.loop})")
    executed = 0
    for loop_index in range(max(1, script.loop)):
        for index, action in enumerate(script.steps, 1):
            try:
                executor.execute(action)
                executed += 1
                if not args.quiet:
                    print(f"  {index:>3}/{len(script.steps)} {action.describe()}")
            except Exception as exc:
                print(f"  {index:>3}/{len(script.steps)} FAILED {action.describe()}: {exc}", file=sys.stderr)
                if args.stop_on_error:
                    return 1
    print(f"TinyTask: {executed} action(s) executed")
    return 0


def cmd_record(args: argparse.Namespace) -> int:
    recorder = Recorder()
    if not recorder.start():
        print("TinyTask: recording needs the optional 'pynput' package (pip install pynput)", file=sys.stderr)
        return 2
    print(f"TinyTask: recording for {args.seconds}s, press Ctrl+C to stop early")
    started = time.time()
    try:
        while time.time() - started < args.seconds:
            time.sleep(0.2)
    except KeyboardInterrupt:
        pass
    script = recorder.stop()
    script.name = args.file.rsplit("/", 1)[-1].rsplit("\\", 1)[-1].replace(".pcascript", "")
    path = script.save(args.file)
    print(f"TinyTask: saved {len(script.steps)} actions to {path}")
    return 0


def cmd_convert(args: argparse.Namespace) -> int:
    raw = open(args.input, encoding="utf-8").read()
    script = parse_text(raw, name=args.input.rsplit("/", 1)[-1])
    path = script.save(args.output)
    print(f"TinyTask: wrote {path} ({len(script.steps)} steps)")
    return 0


def cmd_show(args: argparse.Namespace) -> int:
    script = load(args.file)
    if args.json:
        print(json.dumps(script.to_dict(), indent=2))
        return 0
    print(f"# {script.name} - {len(script.steps)} steps, loop {script.loop}, speed {script.speed}")
    for index, line in enumerate(script.lines(), 1):
        print(f"{index:>3}  {line}")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="TinyTask", description="PC Auto macro recorder/player")
    parser.add_argument("--version", action="version", version=f"TinyTask (PC Auto {__version__})")
    sub = parser.add_subparsers(dest="command", required=True)

    run = sub.add_parser("run", aliases=["play"], help="play a .pcascript file")
    run.add_argument("file")
    run.add_argument("--speed", type=float, default=0)
    run.add_argument("--loop", type=int, default=0)
    run.add_argument("--yes", action="store_true", help="skip approval prompts")
    run.add_argument("--guard", choices=["auto", "confirm", "strict", "dry"], default="confirm")
    run.add_argument("--timeout", type=float, default=60)
    run.add_argument("--dry-run", action="store_true")
    run.add_argument("--stop-on-error", action="store_true")
    run.add_argument("--quiet", action="store_true")
    run.set_defaults(func=cmd_run)

    record = sub.add_parser("record", help="record mouse/keyboard into a script")
    record.add_argument("file")
    record.add_argument("--seconds", type=float, default=60)
    record.set_defaults(func=cmd_record)

    convert = sub.add_parser("convert", help="convert the text DSL to JSON")
    convert.add_argument("input")
    convert.add_argument("output")
    convert.set_defaults(func=cmd_convert)

    show = sub.add_parser("show", help="print a script as text")
    show.add_argument("file")
    show.add_argument("--json", action="store_true")
    show.set_defaults(func=cmd_show)

    args = parser.parse_args(argv)
    setup_logging("WARNING", quiet=True)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
