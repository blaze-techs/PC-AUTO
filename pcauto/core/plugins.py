"""Tools the AI may call: built-in PC control plus user plugins.

Built-ins wrap the same executor, agent, power and camera code the phone and the
console use, so the AI cannot do anything the human could not.  Users add their
own plugins as JSON files in ``<home>/plugins/``:

    {"name": "desk_light", "description": "Switch the desk light on or off",
     "parameters": {"type": "object",
                    "properties": {"on": {"type": "boolean"}}},
     "type": "http", "method": "POST",
     "url": "http://192.168.1.50/api/light", "body": {"on": "{{on}}"}}

    {"name": "nightly_backup", "description": "Run the backup script",
     "parameters": {"type": "object", "properties": {}},
     "type": "command", "command": "robocopy C:/work D:/backup /MIR"}

``command`` plugins need ``allow_shell`` (``--allow-shell``) and are refused in
dry/strict guard modes; ``http`` plugins only reach http(s) URLs.
"""
from __future__ import annotations

import json
import logging
import re
import shlex
import subprocess
import time
import urllib.request
from pathlib import Path
from typing import Any

log = logging.getLogger(__name__)

DESTRUCTIVE = {"shutdown", "restart", "logoff", "sleep", "hibernate"}

BUILTINS: list[dict[str, Any]] = [
    {
        "name": "pc_task",
        "description": ("Hand a goal to the computer-use agent: it looks at the screen and "
                        "operates the mouse and keyboard until the goal is done. Use this for "
                        "anything that needs several UI steps."),
        "parameters": {"type": "object", "properties": {
            "goal": {"type": "string", "description": "What should be achieved on this PC"}},
            "required": ["goal"]},
    },
    {
        "name": "open_app",
        "description": "Open an application or a file by name, e.g. notepad, calc, chrome, C:/report.docx",
        "parameters": {"type": "object", "properties": {
            "target": {"type": "string"}}, "required": ["target"]},
    },
    {
        "name": "type_text",
        "description": "Type text into whatever window has focus.",
        "parameters": {"type": "object", "properties": {
            "text": {"type": "string"}}, "required": ["text"]},
    },
    {
        "name": "press_keys",
        "description": "Press a key or shortcut, e.g. 'enter', 'ctrl+s', 'alt+tab'.",
        "parameters": {"type": "object", "properties": {
            "keys": {"type": "string"}}, "required": ["keys"]},
    },
    {
        "name": "click",
        "description": "Click at a pixel position on the screen.",
        "parameters": {"type": "object", "properties": {
            "x": {"type": "integer"}, "y": {"type": "integer"},
            "button": {"type": "string", "enum": ["left", "right", "middle"]}},
            "required": ["x", "y"]},
    },
    {
        "name": "run_script",
        "description": ("Run a PC Auto script: a list of action objects such as "
                        "{\"type\":\"click\",\"x\":10,\"y\":20}."),
        "parameters": {"type": "object", "properties": {
            "steps": {"type": "array", "items": {"type": "object"}}}, "required": ["steps"]},
    },
    {
        "name": "power",
        "description": ("Control the PC's power: sleep, hibernate, shutdown, restart, lock, "
                        "logoff, cancel. Destructive ones need confirm=true and the user's yes."),
        "parameters": {"type": "object", "properties": {
            "action": {"type": "string", "enum": ["sleep", "hibernate", "shutdown", "restart",
                                                  "lock", "logoff", "cancel"]},
            "confirm": {"type": "boolean"},
            "delay": {"type": "integer", "description": "seconds before acting"}},
            "required": ["action"]},
    },
    {
        "name": "screenshot",
        "description": "Capture the screen and report where it was saved.",
        "parameters": {"type": "object", "properties": {}},
    },
    {
        "name": "camera_snapshot",
        "description": "Take a still from the phone camera (the phone must be streaming).",
        "parameters": {"type": "object", "properties": {}},
    },
    {
        "name": "pc_status",
        "description": "Report what the PC is doing: agent state, guard mode, power state, camera.",
        "parameters": {"type": "object", "properties": {}},
    },
]


class PluginError(Exception):
    pass


def _tool_schema(name: str, description: str, parameters: dict) -> dict:
    return {"type": "function", "function": {"name": name, "description": description,
                                             "parameters": parameters}}


def _substitute(value: Any, args: dict[str, Any]) -> Any:
    if isinstance(value, str):
        def replace(match: re.Match) -> str:
            key = match.group(1)
            return str(args.get(key, ""))
        return re.sub(r"\{\{\s*(\w+)\s*\}\}", replace, value)
    if isinstance(value, dict):
        return {k: _substitute(v, args) for k, v in value.items()}
    if isinstance(value, list):
        return [_substitute(v, args) for v in value]
    return value


class PluginRegistry:
    """Built-in PC tools plus the user's own plugin files."""

    def __init__(self, runtime=None, home: Path | None = None, allow_shell: bool = False) -> None:
        self.runtime = runtime
        self.home = Path(home) if home else self._default_home()
        self.allow_shell = allow_shell
        self.state_path = self.home / "plugins.json"
        self.state: dict[str, Any] = {"disabled": [], "calls": 0, "last": {}}
        self.user: dict[str, dict] = {}
        self.load()

    @staticmethod
    def _default_home() -> Path:
        from pcauto.config import home

        return home()

    # ------------------------------------------------------------------ load
    def load(self) -> None:
        try:
            if self.state_path.exists():
                data = json.loads(self.state_path.read_text(encoding="utf-8"))
                if isinstance(data, dict):
                    self.state.update(data)
        except Exception as exc:
            log.warning("cannot read %s: %s", self.state_path, exc)
        self.user = {}
        folder = self.home / "plugins"
        if folder.is_dir():
            for path in sorted(folder.glob("*.json")):
                try:
                    plugin = json.loads(path.read_text(encoding="utf-8"))
                except Exception as exc:
                    log.warning("plugin %s ignored: %s", path.name, exc)
                    continue
                name = str(plugin.get("name") or path.stem).strip()
                if not name or not re.fullmatch(r"[a-zA-Z0-9_]{2,40}", name):
                    log.warning("plugin %s ignored: bad name", path.name)
                    continue
                if plugin.get("type") not in {"http", "command"}:
                    log.warning("plugin %s ignored: type must be http or command", path.name)
                    continue
                plugin["name"] = name
                plugin["source"] = path.name
                self.user[name] = plugin

    def save_state(self) -> None:
        self.home.mkdir(parents=True, exist_ok=True)
        self.state_path.write_text(json.dumps(self.state, indent=2), encoding="utf-8")

    # ------------------------------------------------------------------ view
    def names(self) -> list[str]:
        return [entry["name"] for entry in BUILTINS] + sorted(self.user)

    def enabled(self, name: str) -> bool:
        return name not in set(self.state.get("disabled") or [])

    def set_enabled(self, name: str, enabled: bool) -> bool:
        disabled = set(self.state.get("disabled") or [])
        if enabled:
            disabled.discard(name)
        else:
            disabled.add(name)
        self.state["disabled"] = sorted(disabled)
        self.save_state()
        return self.enabled(name)

    def describe(self, name: str) -> dict:
        for entry in BUILTINS:
            if entry["name"] == name:
                return {**entry, "kind": "builtin", "enabled": self.enabled(name)}
        plugin = self.user.get(name)
        if plugin:
            return {"name": name, "description": plugin.get("description", ""),
                    "parameters": plugin.get("parameters") or {"type": "object", "properties": {}},
                    "kind": plugin.get("type"), "enabled": self.enabled(name),
                    "source": plugin.get("source")}
        raise PluginError(f"unknown plugin {name!r}")

    def list(self) -> list[dict]:
        entries = []
        for entry in BUILTINS:
            entries.append({"name": entry["name"], "description": entry["description"],
                            "kind": "builtin", "enabled": self.enabled(entry["name"])})
        for name, plugin in sorted(self.user.items()):
            entries.append({"name": name, "description": plugin.get("description", ""),
                            "kind": plugin.get("type"), "enabled": self.enabled(name),
                            "source": plugin.get("source"),
                            "runnable": self._runnable(plugin)[0]})
        return entries

    def schema(self) -> list[dict]:
        tools = []
        for entry in BUILTINS:
            if self.enabled(entry["name"]):
                tools.append(_tool_schema(entry["name"], entry["description"],
                                          entry["parameters"]))
        for name, plugin in sorted(self.user.items()):
            if not self.enabled(name):
                continue
            ok, _why = self._runnable(plugin)
            if not ok:
                continue
            tools.append(_tool_schema(name, plugin.get("description", name),
                                      plugin.get("parameters") or {"type": "object",
                                                                   "properties": {}}))
        return tools

    def _runnable(self, plugin: dict) -> tuple[bool, str]:
        if plugin.get("type") == "command":
            if not self.allow_shell:
                return False, "command plugins need --allow-shell"
            if self.runtime is not None:
                mode = getattr(self.runtime.config, "guard_mode", "auto")
                if mode in {"dry", "strict"}:
                    return False, f"blocked by guard mode {mode}"
        return True, ""

    # ------------------------------------------------------------------- run
    def run(self, name: str, args: dict[str, Any]) -> dict:
        args = args or {}
        if not self.enabled(name):
            raise PluginError(f"plugin {name!r} is disabled")
        handler = getattr(self, f"_do_{name}", None)
        if handler is not None:
            result = handler(args)
        elif name in self.user:
            result = self._run_user(self.user[name], args)
        else:
            raise PluginError(f"unknown plugin {name!r}")
        self.state["calls"] = int(self.state.get("calls", 0)) + 1
        self.state.setdefault("last", {})[name] = time.time()
        self.save_state()
        return result if isinstance(result, dict) else {"ok": True, "result": result}

    # --------------------------------------------------------------- builtin
    def _require_runtime(self):
        if self.runtime is None:
            raise PluginError("PC control is not available in this process")
        return self.runtime

    def _do_pc_task(self, args: dict) -> dict:
        runtime = self._require_runtime()
        goal = str(args.get("goal", "")).strip()
        if not goal:
            raise PluginError("goal is required")
        task = runtime.agent.submit(goal, source="ai")
        return {"ok": True, "task_id": task.task_id, "goal": task.goal,
                "note": "the agent is working on it now"}

    def _do_open_app(self, args: dict) -> dict:
        from pcauto.core.actions import Action

        runtime = self._require_runtime()
        target = str(args.get("target", "")).strip()
        if not target:
            raise PluginError("target is required")
        return {"ok": True, "result": runtime.executor.execute(Action.make("open", target=target))}

    def _do_type_text(self, args: dict) -> dict:
        from pcauto.core.actions import Action

        runtime = self._require_runtime()
        text = str(args.get("text", ""))
        return {"ok": True, "result": runtime.executor.execute(Action.make("type", text=text))}

    def _do_press_keys(self, args: dict) -> dict:
        from pcauto.core.actions import Action

        runtime = self._require_runtime()
        keys = str(args.get("keys", "")).strip()
        if not keys:
            raise PluginError("keys is required")
        return {"ok": True, "result": runtime.executor.execute(Action.make("key", keys=keys))}

    def _do_click(self, args: dict) -> dict:
        from pcauto.core.actions import Action

        runtime = self._require_runtime()
        return {"ok": True, "result": runtime.executor.execute(
            Action.make("click", x=int(args.get("x", 0)), y=int(args.get("y", 0)),
                        button=str(args.get("button", "left"))))}

    def _do_run_script(self, args: dict) -> dict:
        from pcauto.core.actions import parse_actions

        runtime = self._require_runtime()
        steps = args.get("steps") or []
        if isinstance(steps, str):
            steps = parse_actions(steps)
        if not steps:
            raise PluginError("steps is required")
        task = runtime.agent.submit("AI script", source="ai-script", steps=steps)
        return {"ok": True, "task_id": task.task_id, "steps": len(steps)}

    def _do_power(self, args: dict) -> dict:
        from pcauto.core import power as power_mod

        runtime = self._require_runtime()
        action = str(args.get("action", "")).lower().strip()
        if action not in {"sleep", "hibernate", "shutdown", "restart", "lock", "logoff", "cancel"}:
            raise PluginError(f"unsupported power action {action!r}")
        guard = getattr(runtime.config, "guard_mode", "auto")
        if action in DESTRUCTIVE:
            if guard in {"dry", "strict"}:
                return {"ok": False, "error": f"{action} is blocked by guard mode {guard}"}
            if not bool(args.get("confirm")):
                return {"ok": False, "error": "needs confirm=true after the user agrees"}
        delay = int(args.get("delay", 0) or 0)
        if action in {"shutdown", "restart"} and delay <= 0:
            delay = 15
        return {"ok": True, "result": power_mod.run(action, delay), "action": action}

    def _do_screenshot(self, args: dict) -> dict:
        runtime = self._require_runtime()
        path = runtime.config.uploads / f"ai-shot-{int(time.time())}.jpg"
        path.parent.mkdir(parents=True, exist_ok=True)
        from pcauto.core.capture import encode_jpeg

        image = runtime.capture.grab()
        jpeg, width, height = encode_jpeg(image, 82, 1600)
        path.write_bytes(jpeg)
        return {"ok": True, "path": str(path), "w": width, "h": height}

    def _do_camera_snapshot(self, args: dict) -> dict:
        runtime = self._require_runtime()
        return {"ok": True, "path": runtime.camera.save_snapshot()}

    def _do_pc_status(self, args: dict) -> dict:
        from pcauto.core import power as power_mod

        runtime = self._require_runtime()
        return {"ok": True, "agent": runtime.agent.snapshot(),
                "guard": runtime.config.guard_mode,
                "power": power_mod.status().to_dict(),
                "camera": runtime.camera.status.to_dict(),
                "remotes": len(runtime.hub.remotes)}

    # ------------------------------------------------------------ user plugin
    def _run_user(self, plugin: dict, args: dict) -> dict:
        ok, why = self._runnable(plugin)
        if not ok:
            raise PluginError(why)
        if plugin.get("type") == "http":
            return self._run_http(plugin, args)
        return self._run_command(plugin, args)

    def _run_http(self, plugin: dict, args: dict) -> dict:
        url = _substitute(str(plugin.get("url", "")), args)
        if not url.lower().startswith(("http://", "https://")):
            raise PluginError("plugin url must be http(s)")
        method = str(plugin.get("method", "POST")).upper()
        body = _substitute(plugin.get("body"), args)
        data = json.dumps(body).encode("utf-8") if body is not None else None
        request = urllib.request.Request(url, data=data, method=method)
        request.add_header("Content-Type", "application/json")
        for name, value in (plugin.get("headers") or {}).items():
            request.add_header(str(name), _substitute(str(value), args))
        try:
            with urllib.request.urlopen(request, timeout=float(plugin.get("timeout", 15))) as response:
                text = response.read().decode("utf-8", errors="replace")[:2000]
                return {"ok": True, "status": response.status, "body": text}
        except Exception as exc:
            return {"ok": False, "error": str(exc)}

    def _run_command(self, plugin: dict, args: dict) -> dict:
        raw = _substitute(str(plugin.get("command", "")), args)
        if not raw.strip():
            raise PluginError("plugin has no command")
        argv = raw if isinstance(raw, list) else shlex.split(raw, posix=False)
        completed = subprocess.run(argv, capture_output=True, text=True, timeout=float(
            plugin.get("timeout", 120)), shell=False)
        return {"ok": completed.returncode == 0, "code": completed.returncode,
                "stdout": (completed.stdout or "")[:2000], "stderr": (completed.stderr or "")[:1000]}
