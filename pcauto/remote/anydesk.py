"""AnyDesk handoff: full remote desktop when the built-in preview is not enough.

PC Auto streams a lightweight JPEG preview and injects input over its own
socket.  That is ideal for an agent, but a human sometimes wants the real thing:
audio, clipboard, file transfer, multi-monitor.  AnyDesk already does all of
that, so PC Auto drives it instead of reimplementing it: it finds the install,
reads the device ID, sets an unattended password and reports both back to the
paired phone.
"""
from __future__ import annotations

import logging
import os
import shutil
import subprocess
import sys
import time
from typing import Any

log = logging.getLogger(__name__)

CANDIDATE_PATHS = [
    r"C:\Program Files\AnyDesk\AnyDesk.exe",
    r"C:\Program Files (x86)\AnyDesk\AnyDesk.exe",
    r"%APPDATA%\AnyDesk\AnyDesk.exe",
    r"%LOCALAPPDATA%\AnyDesk\AnyDesk.exe",
    r"%PROGRAMDATA%\AnyDesk\AnyDesk.exe",
]


def find_anydesk() -> str | None:
    """Return the AnyDesk executable path, or None when it is not installed."""
    if sys.platform != "win32" and not os.environ.get("PCAUTO_ANYDESK"):
        return None
    override = os.environ.get("PCAUTO_ANYDESK")
    if override and os.path.isfile(override):
        return override
    found = shutil.which("anydesk") or shutil.which("AnyDesk")
    if found:
        return found
    for candidate in CANDIDATE_PATHS:
        path = os.path.expandvars(candidate)
        if os.path.isfile(path):
            return path
    return None


def _run(exe: str, *args: str, timeout: float = 12.0) -> str:
    """Run AnyDesk with flags; it is a GUI app, so never block on it forever."""
    creation = 0
    if sys.platform == "win32":  # pragma: no cover - windows only
        creation = 0x08000000  # CREATE_NO_WINDOW
    proc = subprocess.run([exe, *args], capture_output=True, text=True, timeout=timeout,
                          creationflags=creation, errors="replace")
    return (proc.stdout or proc.stderr or "").strip()


def get_id(exe: str) -> str:
    """AnyDesk prints its 9-10 digit address for --get-id."""
    try:
        out = _run(exe, "--get-id")
    except Exception as exc:
        log.debug("anydesk --get-id failed: %s", exc)
        return ""
    digits = "".join(ch for ch in out if ch.isdigit())
    return digits if len(digits) >= 6 else ""


def get_version(exe: str) -> str:
    try:
        out = _run(exe, "--version")
    except Exception:
        return ""
    for token in out.replace("\n", " ").split():
        if token.count(".") >= 2:
            return token
    return out.splitlines()[0][:40] if out else ""


def set_password(exe: str, password: str) -> bool:
    """Set the unattended access password (AnyDesk may show a permission prompt)."""
    if not password:
        return False
    try:
        _run(exe, "--set-password", password)
        return True
    except Exception as exc:  # pragma: no cover - depends on AnyDesk build
        log.warning("could not set AnyDesk password: %s", exc)
        return False


def is_running() -> bool:
    if sys.platform == "win32":  # pragma: no cover - windows only
        try:
            out = subprocess.run(["tasklist", "/FI", "IMAGENAME eq AnyDesk.exe"],
                                 capture_output=True, text=True, timeout=10).stdout
            return "AnyDesk.exe" in out
        except Exception:
            return False
    try:
        return subprocess.run(["pgrep", "-f", "anydesk"], capture_output=True).returncode == 0
    except Exception:
        return False


def launch(exe: str, background: bool = True) -> bool:
    """Start the AnyDesk UI so a human can watch the session."""
    try:
        subprocess.Popen([exe], close_fds=True, stdout=subprocess.DEVNULL,
                         stderr=subprocess.DEVNULL) if background else subprocess.Popen([exe])
        return True
    except Exception as exc:
        log.warning("could not start AnyDesk: %s", exc)
        return False


def status() -> dict[str, Any]:
    exe = find_anydesk()
    if not exe:
        return {
            "installed": False,
            "path": "",
            "id": "",
            "version": "",
            "running": False,
            "hint": "install AnyDesk on the PC (anydesk.com) to unlock full remote desktop",
        }
    return {
        "installed": True,
        "path": exe,
        "id": get_id(exe),
        "version": get_version(exe),
        "running": is_running(),
    }


def prepare(password: str = "", start: bool = True) -> dict[str, Any]:
    """Make the PC reachable: start AnyDesk, set the password, return the address."""
    info = status()
    if not info["installed"]:
        return info
    exe = str(info["path"])
    if start and not info["running"]:
        launch(exe)
        for _ in range(20):
            if is_running():
                break
            time.sleep(0.25)
        info["running"] = is_running()
        if not info["id"]:
            time.sleep(1.0)
            info["id"] = get_id(exe)
    if password:
        info["password_set"] = set_password(exe, password)
        info["password"] = password
    info["ready"] = bool(info["id"])
    return info
