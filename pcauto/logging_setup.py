"""Logging setup: console + rotating file under ``~/.pcauto/logs``."""
from __future__ import annotations

import logging
import logging.handlers
import sys
from pathlib import Path


def setup(level: str = "INFO", log_dir: Path | None = None, quiet: bool = False) -> logging.Logger:
    root = logging.getLogger()
    root.setLevel(getattr(logging, level.upper(), logging.INFO))
    for handler in list(root.handlers):
        root.removeHandler(handler)

    fmt = logging.Formatter("%(asctime)s %(levelname)-7s %(name)s: %(message)s", "%H:%M:%S")

    if not quiet:
        console = logging.StreamHandler(sys.stderr)
        console.setFormatter(fmt)
        root.addHandler(console)

    try:
        directory = log_dir or (Path.home() / ".pcauto" / "logs")
        directory.mkdir(parents=True, exist_ok=True)
        file_handler = logging.handlers.RotatingFileHandler(
            directory / "pcauto.log", maxBytes=2_000_000, backupCount=3, encoding="utf-8")
        file_handler.setFormatter(logging.Formatter(
            "%(asctime)s %(levelname)-7s %(name)s[%(threadName)s]: %(message)s"))
        root.addHandler(file_handler)
    except Exception:
        pass

    logging.getLogger("uvicorn.access").setLevel(logging.WARNING)
    logging.getLogger("websockets").setLevel(logging.WARNING)
    return logging.getLogger("pcauto")
