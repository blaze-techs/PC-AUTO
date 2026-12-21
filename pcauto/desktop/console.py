"""The console inside ``PCAuto.exe``.

A small REPL that reads stdin on a background thread so the HUD keeps drawing.
It is the "everything in one window" surface: pairing, power, camera, updates,
the virtual pad, remote desktop handoffs and the task log.

    PCAuto> help
    PCAuto> status
    PCAuto> power sleep 300        # sleep, wake again in 5 minutes
    PCAuto> power shutdown 60
    PCAuto> camera                 # is the phone sending frames?
    PCAuto> update check
    PCAuto> update apply
"""
from __future__ import annotations

import logging
import shlex
import sys
import threading
import time
from typing import Callable

from pcauto import __version__

log = logging.getLogger(__name__)

HELP = """\
  pairing     code, qr, devices                 show / rotate pairing info
  status      info tasks log clear             what the PC and agent are doing
  power       sleep|hibernate|shutdown|restart|lock|logoff|cancel|wol|wake
              power sleep 300                 sleep and wake again in 5 min
              power wake aa:bb:cc:dd:ee:ff    magic packet to any PC
  camera      status|shot|record|stop         phone camera as a PC video source
  update      check|apply|apk|push            self-update the exe, push the apk
  pad         press a|release a|stick left 0.5 -1|reset|profile <file.vcd>
  remote      anydesk|spacedesk [start|stop|open]
  task        <prompt>                        run a task now
  script      <file.pcascript>                run a script file
  guard       auto|confirm|strict|dry         change the safety mode
  stop        pause|resume|takeover           control the running task
  qr                                          print the pairing QR in the terminal
  quit        exit                            stop PC Auto
"""


class Console:
    """Line-oriented control surface bound to the running runtime."""

    def __init__(self, runtime, stream=None, on_quit: Callable[[], None] | None = None,
                 prompt: str = "PCAuto> ") -> None:
        self.runtime = runtime
        self.stream = stream
        self.on_quit = on_quit
        self.prompt = prompt
        self._thread: threading.Thread | None = None
        self._stop = threading.Event()
        self._pending = ""
        self._commands = {
            "help": self._help, "?": self._help,
            "status": self._status, "info": self._status,
            "pairing": self._pairing, "pair": self._pairing, "qr": self._qr,
            "devices": self._devices, "revoke": self._revoke,
            "power": self._power,
            "camera": self._camera,
            "update": self._update,
            "pad": self._pad, "gamepad": self._pad,
            "remote": self._remote,
            "task": self._task, "prompt": self._task,
            "script": self._script,
            "guard": self._guard,
            "stop": self._stop_task, "pause": self._pause, "resume": self._resume,
            "takeover": self._takeover, "approve": self._approve, "deny": self._deny,
            "tasks": self._tasks, "log": self._log, "clear": self._clear,
            "quit": self._quit, "exit": self._quit,
        }

    # ---------------------------------------------------------------- plumbing
    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._thread = threading.Thread(target=self._loop, name="pcauto-console", daemon=True)
        self._thread.start()

    def _loop(self) -> None:
        while not self._stop.is_set():
            try:
                line = input(self.prompt)
            except (EOFError, KeyboardInterrupt):
                self._stop.set()
                break
            except Exception:
                break
            if not self.execute(line):
                break

    def execute(self, line: str) -> bool:
        """Run one command. Returns ``False`` when the console should stop."""
        line = (line or "").strip()
        if not line:
            return True
        try:
            parts = shlex.split(line)
        except ValueError as exc:
            print(f"  ! {exc}")
            return True
        command, args = parts[0].lower(), parts[1:]
        handler = self._commands.get(command)
        if handler is None:
            self._say(f"unknown command {command!r} - try 'help'")
            return True
        try:
            return handler(args) is not False
        except Exception as exc:
            self._say(f"! {exc}")
            return True

    def _say(self, text: str) -> None:
        print(f"  {text}", flush=True)

    # ---------------------------------------------------------------- commands
    def _help(self, _args: list[str]) -> bool:
        print(HELP, flush=True)
        return True

    def _status(self, _args: list[str]) -> bool:
        rt = self.runtime
        info = rt.hub.pair_info()
        addresses = info["addresses"] or ["127.0.0.1"]
        scheme = "https" if info["tls"] else "http"
        self._say(f"PC Auto {__version__}  agent={rt.agent.state}  guard={rt.config.guard_mode}")
        self._say(f"console  {scheme}://{addresses[0]}:{rt.config.port}/")
        self._say(f"pairing  {info['code']}   devices={len(rt.hub.tokens)}  remotes={len(rt.hub.remotes)}")
        self._say(f"stream   {rt.config.fps:g} fps  q={rt.config.quality}  frames sent={rt.hub.frames_sent}")
        self._say(f"pad      {rt.executor.pad.backend_name}")
        camera = rt.camera.status.to_dict()
        self._say(f"camera   {'live ' + str(camera['fps']) + ' fps' if camera['has_frame'] else 'idle'}")
        return True

    def _pairing(self, _args: list[str]) -> bool:
        info = self.runtime.hub.pair_info()
        addresses = info["addresses"] or ["127.0.0.1"]
        self._say(f"pairing code : {info['code']}")
        for address in addresses[:4]:
            self._say(f"console      : http://{address}:{self.runtime.config.port}/")
        self._say("scan with the phone app or type the code there")
        return True

    def _qr(self, _args: list[str]) -> bool:
        from pcauto.core import qr as qr_mod

        info = self.runtime.hub.pair_info()
        address = (info["addresses"] or ["127.0.0.1"])[0]
        url = qr_mod.pair_url("https" if info["tls"] else "http", address,
                              self.runtime.config.port, code=info["code"])
        print(qr_mod.ascii_art(url), flush=True)
        self._say(url)
        return True

    def _devices(self, _args: list[str]) -> bool:
        tokens = self.runtime.hub.tokens
        if not tokens:
            self._say("no paired devices yet")
            return True
        for token, meta in tokens.items():
            created = time.strftime("%Y-%m-%d %H:%M", time.localtime(meta.get("created", 0)))
            self._say(f"{token[:10]}...  {meta.get('client', '?'):<16} {created}")
        return True

    def _revoke(self, args: list[str]) -> bool:
        if not args:
            self._say("usage: revoke <token-prefix>")
            return True
        prefix = args[0]
        for token in list(self.runtime.hub.tokens):
            if token.startswith(prefix):
                self.runtime.hub.revoke(token)
                self._say(f"revoked {token[:10]}...")
                return True
        self._say("no match")
        return True

    def _power(self, args: list[str]) -> bool:
        from pcauto.core import power as power_mod

        if not args:
            status = power_mod.status().to_dict()
            self._say(f"mac {status['wol_mac'] or 'unknown'}  wake timers {status['wake_timers']}  "
                      f"uptime {int(status['uptime_seconds'] // 60)} min")
            self._say("actions: " + ", ".join(status["actions"]))
            return True
        action = args[0].lower()
        if action in {"status", "state", "info"}:
            self._power([])
            return True
        if action in {"wake", "wol"}:
            mac = args[1] if len(args) > 1 else (power_mod.status().macs or [""])[0]
            self._say(power_mod.wake(mac))
            return True
        if action in {"sleep", "hibernate"} and len(args) > 1:
            self._say(power_mod.arm_wake_timer(float(args[1])))
        delay = int(args[1]) if len(args) > 1 and args[1].isdigit() else 0
        self._say(power_mod.run(action, delay))
        return True

    def _camera(self, args: list[str]) -> bool:
        camera = self.runtime.camera
        sub = (args[0].lower() if args else "status")
        if sub == "status":
            status = camera.status.to_dict()
            self._say(f"frames {status['frames']}  fps {status['fps']}  "
                      f"{status['width']}x{status['height']}  source {status['source'] or '-'}")
            self._say(f"mjpeg  {status['stream_url']}  (token required)")
            return True
        if sub in {"shot", "snapshot"}:
            self._say(camera.save_snapshot())
            return True
        if sub == "record":
            camera.start_recording()
            self._say("recording - 'camera stop' writes a gif")
            return True
        if sub == "stop":
            target = self.runtime.config.uploads / "camera" / f"clip-{int(time.time())}.gif"
            self._say(camera.stop_recording(target))
            return True
        self._say("usage: camera status|shot|record|stop")
        return True

    def _update(self, args: list[str]) -> bool:
        from pcauto.core import update as update_mod

        sub = (args[0].lower() if args else "check")
        if sub == "check":
            result = update_mod.check()
            if not result.get("ok"):
                self._say(f"check failed: {result.get('error')}")
                return True
            state = "newer build available" if result["update_available"] else "up to date"
            self._say(f"current {result['current']}  latest {result['latest']}  ({state})")
            return True
        if sub == "apply":
            self._say("downloading and installing...")
            result = update_mod.apply()
            self._say(result.get("result") or result.get("error") or f"latest {result.get('latest')}")
            return True
        if sub == "push":
            self.runtime.hub.emit({"t": "update", "url": "/api/update/apk",
                                   "notes": "update pushed from the console"})
            self._say(f"update notice sent to {len(self.runtime.hub.remotes)} client(s)")
            return True
        if sub == "apk":
            manifest = update_mod.fetch_manifest()
            path = update_mod.fetch_apk(manifest, self.runtime.update_cache)
            self._say(f"apk {path}")
            return True
        self._say("usage: update check|apply|apk|push")
        return True

    def _pad(self, args: list[str]) -> bool:
        from pcauto.core.actions import Action

        if not args:
            self._say(str(self.runtime.executor.pad.status()))
            return True
        sub = args[0].lower()
        try:
            if sub == "press":
                action = Action.make("pad_button", button=args[1], state="press")
            elif sub == "release":
                action = Action.make("pad_button", button=args[1], state="release")
            elif sub == "stick":
                action = Action.make("pad_stick", stick=args[1], x=float(args[2]), y=float(args[3]))
            elif sub == "trigger":
                action = Action.make("pad_trigger", trigger=args[1], value=float(args[2]))
            elif sub == "reset":
                action = Action.make("pad_reset")
            elif sub == "profile":
                from pcauto.core.gamepad import PadProfile

                text = open(args[1], encoding="utf-8", errors="replace").read()
                profile = PadProfile.from_vcd(text, name=args[1])
                self._say(self.runtime.executor.pad.apply_profile(profile))
                return True
            else:
                self._say("usage: pad [press|release|stick|trigger|reset|profile] ...")
                return True
            self._say(self.runtime.executor.execute(action))
        except Exception as exc:
            self._say(f"! {exc}")
        return True

    def _remote(self, args: list[str]) -> bool:
        sub = (args[0].lower() if args else "anydesk")
        if sub == "anydesk":
            from pcauto.remote import anydesk

            info = anydesk.status()
            self._say(f"anydesk installed={info.get('installed')} id={info.get('id') or '-'}")
            if not info.get("installed"):
                self._say("install AnyDesk to hand over the full desktop")
            return True
        if sub == "spacedesk":
            from pcauto.remote import spacedesk

            action = args[1] if len(args) > 1 else "status"
            info = spacedesk.control(action)
            self._say(f"spacedesk installed={info.get('installed')} service={info.get('service')} "
                      f"{info.get('result') or info.get('error') or info.get('hint', '')}")
            return True
        self._say("usage: remote anydesk|spacedesk [start|stop|open]")
        return True

    def _task(self, args: list[str]) -> bool:
        text = " ".join(args).strip()
        if not text:
            self._say("usage: task <prompt>")
            return True
        task = self.runtime.agent.submit(text, source="console")
        self._say(f"queued {task.task_id}: {task.goal}")
        return True

    def _script(self, args: list[str]) -> bool:
        from pcauto.core.script import load as load_script

        if not args:
            self._say("usage: script <file.pcascript>")
            return True
        script = load_script(args[0])
        task = self.runtime.agent.submit(script.name or args[0], source="script", steps=script.steps)
        self._say(f"queued {task.task_id}: {len(script.steps)} step(s)")
        return True

    def _guard(self, args: list[str]) -> bool:
        if not args:
            self._say(f"guard mode {self.runtime.config.guard_mode}")
            return True
        mode = args[0].lower()
        if mode not in {"auto", "confirm", "strict", "dry"}:
            self._say("usage: guard auto|confirm|strict|dry")
            return True
        self.runtime.config.guard_mode = mode
        self.runtime.executor.guard.mode = mode
        self.runtime.config.save()
        self._say(f"guard mode {mode}")
        return True

    def _stop_task(self, _args: list[str]) -> bool:
        self.runtime.agent.stop()
        self.runtime.executor.stop()
        self._say("stopped")
        return True

    def _pause(self, _args: list[str]) -> bool:
        self.runtime.agent.pause()
        self._say("paused")
        return True

    def _resume(self, _args: list[str]) -> bool:
        self.runtime.agent.resume()
        self._say("resumed")
        return True

    def _takeover(self, _args: list[str]) -> bool:
        self.runtime.agent.takeover()
        self._say("you have the mouse and keyboard")
        return True

    def _approve(self, _args: list[str]) -> bool:
        self._say(f"approved {self.runtime.executor.guard.resolve_any(True)} request(s)")
        return True

    def _deny(self, _args: list[str]) -> bool:
        self._say(f"denied {self.runtime.executor.guard.resolve_any(False)} request(s)")
        return True

    def _tasks(self, _args: list[str]) -> bool:
        tasks = getattr(self.runtime.agent, "tasks", [])
        if not tasks:
            self._say("no tasks yet")
            return True
        for task in tasks[-10:]:
            self._say(f"{task.task_id}  {task.source:<8} {task.state:<16} {task.goal[:60]}")
        return True

    def _log(self, _args: list[str]) -> bool:
        log_dir = self.runtime.config.path.parent / "logs"
        files = sorted(log_dir.glob("*.log")) if log_dir.exists() else []
        if not files:
            self._say("no log files")
            return True
        lines = files[-1].read_text(encoding="utf-8", errors="replace").splitlines()[-15:]
        for line in lines:
            self._say(line)
        return True

    def _clear(self, _args: list[str]) -> bool:
        sys.stdout.write("\x1b[2J\x1b[H")
        sys.stdout.flush()
        return True

    def _quit(self, _args: list[str]) -> bool:
        self._say("shutting down")
        if self.on_quit:
            self.on_quit()
        return False

    def stop(self) -> None:
        self._stop.set()
