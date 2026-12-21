"""Remote power control: sleep, hibernate, shutdown, restart, lock and wake.

Two different problems live here.

*Turning a machine off* is easy - the OS exposes it - so this module wraps
``shutdown``/``SetSuspendState`` and keeps a cancel window open so a wrong tap
on the phone can be undone.

*Turning it back on* is not: a powered-off PC runs no code, so the only way in
is Wake-on-LAN, which needs another awake device on the same network to send a
magic packet. PC Auto therefore

1. reports its own MAC so the phone can wake it directly,
2. can send magic packets to any MAC (to wake a second machine),
3. arms a wake timer before sleeping so the machine comes back by itself.
"""
from __future__ import annotations

import logging
import os
import platform
import shutil
import socket
import struct
import subprocess
import sys
import time
import uuid
from dataclasses import dataclass, field

log = logging.getLogger(__name__)

POWER_ACTIONS = ("sleep", "hibernate", "shutdown", "restart", "lock", "logoff", "cancel")

# Handles must outlive the call: Windows cancels a waitable timer whose handle
# is garbage collected, which would silently drop the wake-up.
_wake_timers: list = []
_pending: dict[str, float] = {}


def _run(args: list[str], timeout: float = 15.0) -> tuple[bool, str]:
    try:
        proc = subprocess.run(args, capture_output=True, text=True, timeout=timeout)
    except Exception as exc:  # pragma: no cover - platform dependent
        return False, str(exc)
    return proc.returncode == 0, (proc.stdout or proc.stderr or "").strip()


def _is_windows() -> bool:
    return os.name == "nt"


def _is_mac() -> bool:
    return sys.platform == "darwin"


# --------------------------------------------------------------------- actions
def sleep() -> str:
    """Suspend to RAM."""
    if _is_windows():
        # SetSuspendState(hibernate=0, force=0, disableWakeEvent=0)
        try:
            import ctypes

            if ctypes.windll.powrprof.SetSuspendState(0, 1, 0):
                return "sleeping"
        except Exception as exc:
            log.debug("SetSuspendState failed: %s", exc)
        ok, out = _run(["rundll32.exe", "powrprof.dll,SetSuspendState", "0,1,0"])
        return "sleeping" if ok else f"failed: {out}"
    if _is_mac():
        ok, out = _run(["pmset", "sleepnow"])
        return "sleeping" if ok else f"failed: {out}"
    if shutil.which("systemctl"):
        ok, out = _run(["systemctl", "suspend"])
        return "sleeping" if ok else f"failed: {out}"
    return "unsupported on this platform"


def hibernate() -> str:
    """Suspend to disk."""
    if _is_windows():
        try:
            import ctypes

            if ctypes.windll.powrprof.SetSuspendState(1, 1, 0):
                return "hibernating"
        except Exception as exc:
            log.debug("SetSuspendState failed: %s", exc)
        return "failed: hibernation not enabled (powercfg /hibernate on)"
    if _is_mac():
        ok, out = _run(["pmset", "hibernate"])
        return "hibernating" if ok else f"failed: {out}"
    if shutil.which("systemctl"):
        ok, out = _run(["systemctl", "hibernate"])
        return "hibernating" if ok else f"failed: {out}"
    return "unsupported on this platform"


def shutdown(delay: int = 0, force: bool = False) -> str:
    """Power off, optionally after ``delay`` seconds (cancellable)."""
    if _is_windows():
        args = ["shutdown", "/s", "/t", str(max(0, int(delay)))]
        if force:
            args.insert(1, "/f")
        ok, out = _run(args)
        if ok:
            _pending["shutdown"] = time.time() + max(0, int(delay))
        return f"shutdown in {delay}s" if ok else f"failed: {out}"
    if shutil.which("systemctl"):
        ok, out = _run(["systemctl", "poweroff"])
        return "shutting down" if ok else f"failed: {out}"
    ok, out = _run(["shutdown", "-h", "now"])
    return "shutting down" if ok else f"failed: {out}"


def restart(delay: int = 0, force: bool = False) -> str:
    if _is_windows():
        args = ["shutdown", "/r", "/t", str(max(0, int(delay)))]
        if force:
            args.insert(1, "/f")
        ok, out = _run(args)
        if ok:
            _pending["restart"] = time.time() + max(0, int(delay))
        return f"restart in {delay}s" if ok else f"failed: {out}"
    if shutil.which("systemctl"):
        ok, out = _run(["systemctl", "reboot"])
        return "restarting" if ok else f"failed: {out}"
    ok, out = _run(["shutdown", "-r", "now"])
    return "restarting" if ok else f"failed: {out}"


def lock() -> str:
    if _is_windows():
        try:
            import ctypes

            if ctypes.windll.user32.LockWorkStation():
                return "locked"
        except Exception as exc:
            log.debug("LockWorkStation failed: %s", exc)
        return "failed"
    if _is_mac():
        ok, out = _run(["pmset", "displaysleepnow"])
        return "locked" if ok else f"failed: {out}"
    for cmd in (["loginctl", "lock-session"], ["xdg-screensaver", "lock"], ["gnome-screensaver-command", "-l"]):
        if shutil.which(cmd[0]):
            ok, out = _run(cmd)
            if ok:
                return "locked"
    return "unsupported on this platform"


def logoff() -> str:
    if _is_windows():
        ok, out = _run(["shutdown", "/l"])
        return "logging off" if ok else f"failed: {out}"
    if shutil.which("loginctl"):
        ok, out = _run(["loginctl", "terminate-user", os.environ.get("USER", "")])
        return "logging off" if ok else f"failed: {out}"
    return "unsupported on this platform"


def cancel() -> str:
    """Abort a pending shutdown/restart (Windows keeps a timer for it)."""
    if _is_windows():
        ok, out = _run(["shutdown", "/a"])
        if ok:
            _pending.clear()
        return "cancelled" if ok else f"nothing to cancel: {out}"
    ok, out = _run(["shutdown", "-c"])
    return "cancelled" if ok else f"nothing to cancel: {out}"


def run(action: str, delay: int = 0, force: bool = False) -> str:
    action = (action or "").lower().strip()
    if action not in POWER_ACTIONS:
        raise ValueError(f"unknown power action {action!r}; try {', '.join(POWER_ACTIONS)}")
    if action == "sleep":
        return sleep()
    if action == "hibernate":
        return hibernate()
    if action == "shutdown":
        return shutdown(delay, force)
    if action == "restart":
        return restart(delay, force)
    if action == "lock":
        return lock()
    if action == "logoff":
        return logoff()
    return cancel()


# ------------------------------------------------------------------ wake-on-lan
def normalise_mac(mac: str) -> str:
    """Accept ``aa:bb:cc:dd:ee:ff``, ``aa-bb-...`` or ``aabbccddeeff``."""
    cleaned = "".join(ch for ch in (mac or "") if ch in "0123456789abcdefABCDEF")
    if len(cleaned) != 12:
        raise ValueError(f"not a MAC address: {mac!r}")
    return cleaned.lower()


def magic_packet(mac: str) -> bytes:
    """The 102-byte payload: six 0xFF bytes then the MAC repeated 16 times."""
    raw = bytes.fromhex(normalise_mac(mac))
    return b"\xff" * 6 + raw * 16


def wake(mac: str, broadcast: str = "255.255.255.255", port: int = 9, repeat: int = 3) -> str:
    """Send magic packets; the target must have WoL enabled in the BIOS/NIC."""
    payload = magic_packet(mac)
    sent = 0
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
        for _ in range(max(1, repeat)):
            try:
                sock.sendto(payload, (broadcast, port))
                sent += 1
            except OSError as exc:
                log.warning("wake packet to %s failed: %s", broadcast, exc)
    return f"sent {sent} magic packet(s) for {mac} to {broadcast}:{port}"


def local_macs() -> list[str]:
    """Best-effort list of this machine's MAC addresses."""
    macs: list[str] = []
    node = uuid.getnode()
    if node and not (node >> 40) & 1:  # 0x010000000000 set means randomised
        macs.append(":".join(f"{(node >> shift) & 0xFF:02x}" for shift in range(40, -1, -8)))
    if _is_windows():
        ok, out = _run(["getmac", "/fo", "csv", "/nh"])
        if ok:
            for line in out.splitlines():
                parts = [p.strip('" ') for p in line.split(",")]
                if parts and parts[0].count("-") == 5:
                    macs.append(parts[0].replace("-", ":").lower())
    else:
        for name in ("/sys/class/net",):
            try:
                for iface in os.listdir(name):
                    try:
                        with open(os.path.join(name, iface, "address"), encoding="ascii") as handle:
                            value = handle.read().strip()
                        if value and value != "00:00:00:00:00:00":
                            macs.append(value)
                    except OSError:
                        continue
            except OSError:
                pass
    return sorted({m for m in macs if len(m) == 17})


# --------------------------------------------------------------- wake timers
def arm_wake_timer(seconds: float) -> str:
    """Wake this machine in ``seconds`` even if it is asleep.

    On Windows this uses a waitable timer with ``fResume=TRUE``, the same
    mechanism ``powercfg`` exposes as "allow wake timers". The handle is kept
    alive for the life of the process, so the timer survives sleep but not an
    exit - arm it right before sleeping.
    """
    seconds = float(seconds)
    if seconds <= 0:
        raise ValueError("wake timer needs a positive delay")
    if _is_windows():
        import ctypes
        from ctypes import wintypes

        kernel32 = ctypes.windll.kernel32
        kernel32.CreateWaitableTimerW.restype = wintypes.HANDLE
        handle = kernel32.CreateWaitableTimerW(None, False, None)
        if not handle:
            raise OSError("CreateWaitableTimer failed")
        due = ctypes.c_longlong(-int(seconds * 10_000_000))
        if not kernel32.SetWaitableTimerW(handle, ctypes.byref(due), 0, None, None, True):
            raise OSError("SetWaitableTimer failed")
        _wake_timers.append(handle)
        return f"wake timer armed for {int(seconds)}s"
    if _is_mac() or shutil.which("rtcwake"):
        ok, out = _run(["rtcwake", "-m", "no", "-s", str(int(seconds))])
        return f"wake timer armed for {int(seconds)}s" if ok else f"failed: {out}"
    return "wake timers are not supported on this platform"


def arm_wake_at(hhmm: str) -> str:
    """Arm a wake timer for a wall-clock time such as ``06:30``."""
    try:
        hour, minute = (int(part) for part in hhmm.split(":", 1))
    except Exception as exc:
        raise ValueError("time must look like HH:MM") from exc
    now = time.localtime()
    target = time.mktime((now.tm_year, now.tm_mon, now.tm_mday, hour, minute, 0, 0, 0, -1))
    if target <= time.time():
        target += 86400
    return arm_wake_timer(target - time.time())


# --------------------------------------------------------------------- status
@dataclass
class PowerStatus:
    platform: str = field(default_factory=platform.system)
    hostname: str = field(default_factory=socket.gethostname)
    macs: list[str] = field(default_factory=list)
    wake_timers: int = 0
    pending_shutdown: bool = False
    uptime_seconds: float = 0.0
    can_hibernate: bool = False

    def to_dict(self) -> dict:
        return {
            "platform": self.platform,
            "hostname": self.hostname,
            "macs": self.macs,
            "wol_mac": self.macs[0] if self.macs else "",
            "wake_timers": self.wake_timers,
            "pending_shutdown": self.pending_shutdown,
            "uptime_seconds": round(self.uptime_seconds, 1),
            "can_hibernate": self.can_hibernate,
            "actions": list(POWER_ACTIONS),
        }


def _uptime() -> float:
    if _is_windows():
        try:
            import ctypes

            return ctypes.windll.kernel32.GetTickCount64() / 1000.0
        except Exception:
            return 0.0
    try:
        with open("/proc/uptime", encoding="ascii") as handle:
            return float(handle.read().split()[0])
    except OSError:
        return 0.0


def status() -> PowerStatus:
    now = time.time()
    for key, when in list(_pending.items()):
        if when <= now:
            _pending.pop(key, None)
    return PowerStatus(
        macs=local_macs(),
        wake_timers=len(_wake_timers),
        pending_shutdown=bool(_pending),
        uptime_seconds=_uptime(),
        can_hibernate=os.path.exists("C:\\hiberfil.sys") if _is_windows() else True,
    )
