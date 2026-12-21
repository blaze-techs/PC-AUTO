"""Safety layer: risk classification, approval gates and takeover.

Three tiers, mirroring how Skydive pauses before irreversible actions:

``safe``     run immediately
``confirm``  pause and wait for a human "approve" (phone, browser or hotkey)
``blocked``  never executed, reported to the operator
"""
from __future__ import annotations

import fnmatch
import logging
import re
import threading
import time
import uuid
from dataclasses import dataclass, field
from typing import Callable

from pcauto.core.actions import Action

log = logging.getLogger(__name__)

SAFE, CONFIRM, BLOCKED = "safe", "confirm", "blocked"

# Anything that can destroy data, brick the OS, exfiltrate secrets or disable
# protection is refused outright.  These run as substrings against a normalised
# lowercase command.
BLOCKED_COMMANDS = [
    r"rm\s+-rf\s+/(?:\s|$)",
    r"rm\s+-rf\s+/\*",
    r"\bmkfs(\.\w+)?\b",
    r"\bdd\s+if=.*of=/dev/[sh]d",
    r":\(\)\s*\{\s*:\|:&\s*\};:",
    r"\bformat\s+[a-z]:",
    r"del\s+/[fsq].*[a-z]:\\",
    r"\bdiskpart\b",
    r"\bbcdedit\b",
    r"\bvssadmin\s+delete\b",
    r"\bcipher\s+/w\b",
    r"\breg\s+delete\s+hklm",
    r"\bshutdown\b.*(/s|/r|-h|-r)",
    r"\bpoweroff\b",
    r"\bhalt\b",
    r"remove-item\s+.*-recurse.*c:\\\\",
    r"\bcurl\b[^|]*\|\s*(ba)?sh",
    r"\bwget\b[^|]*\|\s*(ba)?sh",
    r"invoke-expression.*downloadstring",
    r"\biwr\b.*\|\s*iex",
    r"powershell.*-enc(odedcommand)?\s",
    r"\bnet\s+user\s+\S+\s+\S+\s+/add",
    r"\bnc\b\s+-[el].*\b(sh|bash)\b",
    r"\bchmod\s+777\s+/",
    r"\bhistory\s+-c\b",
    r"\bsudo\s+rm\b",
]

# Recoverable but consequential: ask first.
CONFIRM_COMMANDS = [
    r"\bdel\b", r"\brm\b", r"\brmdir\b", r"\bremove-item\b", r"\bmv\b", r"\bmove\b",
    r"\btaskkill\b", r"\bkill\b", r"\bstop-process\b", r"\bpip\s+install\b",
    r"\bnpm\s+install\b", r"\bgit\s+push\b", r"\bgit\s+reset\s+--hard\b",
    r"\bgit\s+clean\b", r"\breg\s+add\b", r"\breg\s+delete\b",
    r"\bschtasks\b", r"\bsc\s+delete\b", r"\buninstall\b",
]

BLOCKED_KEY_COMBOS = {"ctrl+alt+delete", "ctrl+alt+del", "alt+f4", "ctrl+shift+escape"}

CONFIRM_OPEN_SUFFIXES = (".exe", ".msi", ".bat", ".cmd", ".ps1", ".vbs", ".scr", ".reg")

SENSITIVE_TEXT = re.compile(
    r"(password|passwd|secret|api[_-]?key|token|credit card|ssn|social security)", re.I
)


@dataclass
class Decision:
    level: str
    reason: str = ""
    matched: str = ""

    @property
    def allowed(self) -> bool:
        return self.level == SAFE

    @property
    def blocked(self) -> bool:
        return self.level == BLOCKED


def classify(action: Action) -> Decision:
    """Decide how dangerous an action is."""
    t, p = action.type, action.params

    if t == "shell":
        cmd = str(p.get("command", ""))
        flat = re.sub(r"\s+", " ", cmd.strip().lower())
        for pattern in BLOCKED_COMMANDS:
            if re.search(pattern, flat):
                return Decision(BLOCKED, "command can destroy the machine or exfiltrate data", pattern)
        for pattern in CONFIRM_COMMANDS:
            if re.search(pattern, flat):
                return Decision(CONFIRM, "command changes files or installed software", pattern)
        return Decision(CONFIRM, "running a shell command needs confirmation", "shell")

    if t == "key":
        combo = re.sub(r"\s+", "", str(p.get("keys", "")).lower())
        if combo in BLOCKED_KEY_COMBOS:
            return Decision(BLOCKED, "system-reserved key combination", combo)
        return Decision(SAFE)

    if t == "open":
        target = str(p.get("target", "")).lower()
        if target.endswith(CONFIRM_OPEN_SUFFIXES):
            return Decision(CONFIRM, "launching an executable or installer", target.rsplit(".", 1)[-1])
        return Decision(SAFE)

    if t == "type":
        text = str(p.get("text", ""))
        if len(text) > 4000:
            return Decision(CONFIRM, "very long text injection", "long_text")
        if SENSITIVE_TEXT.search(text) and len(text) < 200:
            return Decision(CONFIRM, "text looks like a credential", "sensitive_text")
        return Decision(SAFE)

    if t == "finish":
        return Decision(SAFE)

    if t == "pad_profile":
        path = str(p.get("path", ""))
        if path and path.lower().endswith((".exe", ".bat", ".cmd", ".ps1", ".dll", ".msi")):
            return Decision(CONFIRM, "loading a profile from an executable file", "pad_profile_binary")
        return Decision(SAFE)

    if t == "power":
        name = str(p.get("name", "sleep")).lower()
        if name in {"wake", "wol", "wake_timer"}:
            return Decision(SAFE)
        if name == "lock":
            return Decision(SAFE)
        return Decision(CONFIRM, f"power {name} ends the session", f"power_{name}")

    if t == "camera":
        return Decision(SAFE)

    if t in {"move", "click", "drag", "scroll", "wait", "annotate", "speak", "ask", "screenshot",
             "pad_button", "pad_dpad", "pad_stick", "pad_trigger", "pad_reset"}:
        return Decision(SAFE)

    return Decision(CONFIRM, f"unknown action type {t}", t)


@dataclass
class PendingApproval:
    request_id: str
    action: dict
    reason: str
    created: float = field(default_factory=time.time)
    event: threading.Event = field(default_factory=threading.Event)
    approved: bool = False


class Guard:
    """Applies :func:`classify` and blocks on human approvals.

    ``mode``:
      ``auto``    - safe actions run, ``confirm`` actions are auto-approved
      ``confirm`` - ``confirm`` actions wait for a human (default)
      ``strict``  - every action except ``wait``/``finish`` needs approval
      ``dry``     - nothing is executed, decisions are only logged
    """

    def __init__(self, mode: str = "confirm", timeout: float = 90.0,
                 emit: Callable[[dict], None] | None = None,
                 allow_patterns: list[str] | None = None) -> None:
        self.mode = mode
        self.timeout = timeout
        self.emit = emit or (lambda _m: None)
        self.allow_patterns = allow_patterns or []
        self.pending: dict[str, PendingApproval] = {}
        self._lock = threading.Lock()
        self.denied_count = 0
        self.approved_count = 0

    def check(self, action: Action) -> Decision:
        decision = classify(action)
        description = action.describe()
        for pattern in self.allow_patterns:
            if fnmatch.fnmatch(description.lower(), pattern.lower()):
                return Decision(SAFE, f"allowed by rule {pattern}", pattern)
        if self.mode == "dry":
            return Decision(SAFE, "dry mode: not executed", "dry")
        if self.mode == "strict" and action.type not in {"wait", "finish", "screenshot"}:
            return Decision(CONFIRM, "strict mode: every action is approved", "strict")
        if self.mode == "auto" and decision.level == CONFIRM:
            return Decision(SAFE, "auto-approved by mode", decision.matched)
        return decision

    def request(self, action: Action, reason: str) -> bool:
        """Emit an approval request and block until resolved or timed out."""
        pending = PendingApproval(uuid.uuid4().hex[:8], action.to_dict(), reason)
        with self._lock:
            self.pending[pending.request_id] = pending
        self.emit({
            "t": "approval_request",
            "request_id": pending.request_id,
            "action": pending.action,
            "reason": reason,
            "description": action.describe(),
            "timeout": self.timeout,
        })
        log.info("waiting for approval: %s (%s)", action.describe(), reason)
        try:
            got = pending.event.wait(timeout=self.timeout)
        finally:
            with self._lock:
                self.pending.pop(pending.request_id, None)
        if not got:
            self.denied_count += 1
            self.emit({"t": "log", "level": "warn", "text": f"approval timed out: {action.describe()}"})
            return False
        if pending.approved:
            self.approved_count += 1
        else:
            self.denied_count += 1
        return pending.approved

    def resolve(self, request_id: str, approved: bool) -> bool:
        with self._lock:
            pending = self.pending.get(request_id)
        if not pending:
            return False
        pending.approved = approved
        pending.event.set()
        return True

    def resolve_any(self, approved: bool) -> int:
        with self._lock:
            items = list(self.pending.values())
        for item in items:
            item.approved = approved
            item.event.set()
        return len(items)
