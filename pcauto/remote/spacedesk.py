"""spacedesk handoff: use a phone or tablet as an extra monitor.

spacedesk (datronicsoft) installs a signed virtual display driver plus a
``spacedeskService``; its own ``spacedeskConsole.exe`` is only the settings
window. PC Auto cannot ship an equivalent driver - that needs a WHQL-signed
kernel component - so it detects spacedesk, reports and controls the service,
and opens the console, while its own stream covers the single-screen case.

Registry keys read here match spacedeskConsole.exe's own lookups:
``HKLM\\SOFTWARE\\datronicsoft\\spacedesk`` and the service
``SYSTEM\\CurrentControlSet\\Services\\spacedeskService``.
"""
from __future__ import annotations

import glob
import logging
import os
import shutil
import subprocess
from dataclasses import dataclass, field
from pathlib import Path

log = logging.getLogger(__name__)

SERVICE = "spacedeskService"
CONSOLE_NAMES = ("spacedeskConsole.exe",)
SEARCH_DIRS = (
    r"C:\Program Files\spacedesk",
    r"C:\Program Files (x86)\spacedesk",
    r"C:\Program Files\datronicsoft\spacedesk",
)


def _run(args: list[str], timeout: float = 15.0) -> tuple[bool, str]:
    try:
        proc = subprocess.run(args, capture_output=True, text=True, timeout=timeout)
    except Exception as exc:
        return False, str(exc)
    return proc.returncode == 0, (proc.stdout or proc.stderr or "").strip()


def _registry_value(key: str, name: str) -> str:
    if os.name != "nt":
        return ""
    try:
        import winreg

        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, key) as handle:
            value, _ = winreg.QueryValueEx(handle, name)
            return str(value)
    except Exception:
        return ""


def find_console() -> Path | None:
    """Locate ``spacedeskConsole.exe`` in the usual install roots or PATH."""
    for directory in SEARCH_DIRS:
        for name in CONSOLE_NAMES:
            candidate = Path(directory) / name
            if candidate.exists():
                return candidate
    for name in CONSOLE_NAMES:
        found = shutil.which(name)
        if found:
            return Path(found)
    for pattern in (r"C:\Program Files*\spacedesk*\**\spacedeskConsole.exe",):
        matches = glob.glob(pattern, recursive=True)
        if matches:
            return Path(matches[0])
    return None


def service_state() -> str:
    """``running`` / ``stopped`` / ``absent``."""
    if os.name != "nt":
        return "unsupported"
    ok, out = _run(["sc", "query", SERVICE])
    if not ok and "FAILED" in out.upper():
        return "absent"
    upper = out.upper()
    if "RUNNING" in upper:
        return "running"
    if "STOPPED" in upper:
        return "stopped"
    return "unknown"


@dataclass
class SpacedeskInfo:
    installed: bool = False
    console: str = ""
    service: str = "absent"
    server_port: int = 0
    version: str = ""
    hint: str = ""
    notes: list[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        return {
            "installed": self.installed,
            "console": self.console,
            "service": self.service,
            "server_port": self.server_port,
            "version": self.version,
            "hint": self.hint,
            "notes": self.notes,
        }


def status() -> SpacedeskInfo:
    console = find_console()
    state = service_state()
    version = _registry_value(r"SOFTWARE\datronicsoft\spacedesk", "Version")
    port_raw = _registry_value(r"SOFTWARE\datronicsoft\spacedesk\Server", "Port")
    info = SpacedeskInfo(installed=bool(console) or state in {"running", "stopped"},
                         console=str(console or ""), service=state,
                         server_port=int(port_raw) if port_raw.isdigit() else 0,
                         version=version)
    info.notes = [
        "PC Auto streams this desktop to the phone; spacedesk adds a real extra monitor.",
        "An extra monitor needs spacedesk's signed virtual display driver.",
    ]
    if not info.installed:
        info.hint = "install spacedesk from spacedesk.net to use the phone as a second screen"
    elif state == "stopped":
        info.hint = "spacedesk service is stopped - start it to attach the virtual display"
    else:
        info.hint = "spacedesk is ready - connect from the spacedesk Android app"
    return info


def control(action: str) -> dict:
    """``status`` / ``start`` / ``stop`` / ``restart`` / ``open``."""
    action = (action or "status").lower()
    if action == "status":
        return status().to_dict()
    if action == "open":
        console = find_console()
        if not console:
            return {"ok": False, **status().to_dict()}
        try:
            subprocess.Popen([str(console)])
            return {"ok": True, "result": "opened spacedesk console", **status().to_dict()}
        except Exception as exc:
            return {"ok": False, "error": str(exc), **status().to_dict()}
    if os.name != "nt":
        return {"ok": False, "error": "spacedesk is Windows-only", **status().to_dict()}
    commands = {"start": ["sc", "start", SERVICE], "stop": ["sc", "stop", SERVICE],
                "restart": ["sc", "stop", SERVICE]}
    if action not in commands:
        return {"ok": False, "error": f"unknown action {action}", **status().to_dict()}
    ok, out = _run(commands[action])
    if ok and action == "restart":
        _run(["sc", "start", SERVICE])
    return {"ok": ok, "result": out, "action": action, **status().to_dict()}
