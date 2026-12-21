"""FastAPI application: REST + WebSocket endpoints for remotes.

Routes
------
``GET  /``                    browser console
``GET  /api/health``          liveness (no auth)
``GET  /api/info``            pairing code + LAN addresses
``POST /api/pair``            exchange the 6-digit code for a token
``POST /api/upload``          upload a script / video / text prompt
``GET  /api/state``           agent snapshot
``POST /api/command``         one-shot prompt (automation friendly)
``GET  /api/screenshot.jpg``  single frame
``GET  /api/power``           MACs, wake timers, supported power actions
``POST /api/power``           sleep / hibernate / shutdown / restart / lock / wake
``GET  /api/camera/*``        phone camera as a still, an MJPEG stream or status
``GET  /api/qr.png``          pairing QR code
``GET  /api/discover``        LAN beacon information
``GET  /api/update``          is a newer exe/apk published?
``POST /api/update/apply``    install it on this PC
``POST /api/update/push``     tell connected phones about a newer apk
``GET  /api/remote/spacedesk``  second-screen driver status
``WS   /ws/remote``           phone / browser: frames in, commands out
``WS   /ws/desktop``          reserved for a detached desktop agent
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import secrets
import time
import uuid
from pathlib import Path
from typing import Any

from contextlib import asynccontextmanager

from fastapi import Depends, FastAPI, File, Header, HTTPException, Query, UploadFile, WebSocket, WebSocketDisconnect
from fastapi.responses import HTMLResponse, JSONResponse, Response

from pcauto import __version__
from pcauto.config import Config
from pcauto.core.actions import Action, parse_actions
from pcauto.core.asr import StreamingTranscriber, Transcriber
from pcauto.core import ai as ai_mod
from pcauto.core import links as links_mod
from pcauto.core import power as power_mod
from pcauto.core import qr as qr_mod
from pcauto.core.plugins import PluginRegistry
from pcauto.core import update as update_mod
from pcauto.core.camera import BOUNDARY, PhoneCamera
from pcauto.core.capture import FrameStream, ScreenCapture, encode_jpeg
from pcauto.core.gamepad import PadProfile
from pcauto.core.script import load as load_script
from pcauto.core.video import video_to_plan
from pcauto.protocol import (C_ANNOTATE, C_AUDIO, C_CAMERA, C_CONTROL, C_PING, C_POWER, C_PROMPT,
                             C_TAP, C_UPLOAD, C_VOICE_TEXT, E_ERROR, E_LOG, E_PONG, E_STATE,
                             E_UPDATE, encode_frame, msg)
from pcauto.server.console import CONSOLE_HTML
from pcauto.server import hub as hub_mod
from pcauto.server.hub import Hub, PairingError

log = logging.getLogger(__name__)

# What a phone gets from /api/pair. One code, every feature, no second link.
ADMIN_CAPS = (
    "screen", "input", "files", "camera", "mic", "power", "gamepad",
    "ai", "ai_control", "plugins", "update", "remote", "devices",
)


class Runtime:
    """Everything the app needs, assembled by :func:`pcauto.desktop.main`."""

    def __init__(self, config: Config, hub: Hub, agent, executor, capture: ScreenCapture,
                 hud=None, stream: FrameStream | None = None) -> None:
        self.config = config
        self.hub = hub
        self.agent = agent
        self.executor = executor
        self.capture = capture
        self.hud = hud
        self.stream = stream
        self.transcriber = Transcriber(
            model_size=config.asr_model_size,
            api_key=os.environ.get("OPENAI_API_KEY", ""),
            base_url=(config.llm_base_url or os.environ.get("OPENAI_BASE_URL") or "https://api.openai.com/v1"),
        )
        self.uploads: dict[str, dict] = {}
        self.camera = PhoneCamera(save_dir=config.uploads / "camera")
        executor.camera = self.camera
        executor.camera_dir = config.uploads / "camera"
        self.beacon = None
        self.update_cache = config.uploads / "updates"

        self.ai = ai_mod.AIConfig.load()
        self.plugins = PluginRegistry(runtime=self, allow_shell=bool(config.allow_shell))
        self.links = links_mod.LinkStore()
        self.ai_sessions: dict[str, ai_mod.AISession] = {}
        self.ai_started = time.time()

    # ------------------------------------------------------------------ AI
    def ai_session(self, client: str) -> ai_mod.AISession:
        session = self.ai_sessions.get(client)
        if session is None:
            session = ai_mod.AISession(self.ai, plugins=self.plugins)
            self.ai_sessions[client] = session
        session.config = self.ai
        session.plugins = self.plugins
        return session

    def ai_chat(self, text: str, client: str = "local", control: bool | None = None,
                reset: bool = False) -> dict:
        session = self.ai_session(client)
        if reset:
            session.reset()
        result = session.ask(text, allow_control=control,
                             on_action=lambda action: hub_emit_action(self, action))
        result["client"] = client
        return result

    def submit_prompt(self, text: str, mode: str = "auto", source: str = "prompt") -> dict:
        text = (text or "").strip()
        if not text:
            raise HTTPException(400, "empty prompt")
        if mode == "script":
            actions = parse_actions(text)
            task = self.agent.submit(text.splitlines()[0] if text else "script", source="script", steps=actions)
        else:
            task = self.agent.submit(text, source=source)
        return {"task_id": task.task_id, "goal": task.goal, "source": task.source}

    def handle_upload(self, upload_id: str, kind: str | None, text: str | None) -> dict:
        record = self.uploads.get(upload_id)
        if not record:
            raise HTTPException(404, "unknown upload")
        path = Path(record["path"])
        detected = kind or record["kind"]
        goal = text or path.stem

        if detected == "script":
            script = load_script(path)
            task = self.agent.submit(script.name or goal, source="script", steps=script.steps)
            return {"task_id": task.task_id, "kind": "script", "steps": len(script.steps)}
        if detected == "video":
            plan = video_to_plan(str(path), goal=goal, llm=self.agent.llm)
            task = self.agent.submit(plan.goal or goal, source="video", steps=plan.script.steps)
            return {"task_id": task.task_id, "kind": "video", "steps": len(plan.script.steps),
                    "engine": plan.engine}
        content = path.read_text(encoding="utf-8", errors="replace")
        task = self.agent.submit(content.strip() or goal, source="prompt")
        return {"task_id": task.task_id, "kind": "text"}


def hub_emit_action(runtime: "Runtime", action: dict) -> None:
    """Show AI tool calls in the desktop console and on connected phones."""
    tool = action.get("tool", "?")
    result = action.get("result") or {}
    ok = bool(result.get("ok", True)) if isinstance(result, dict) else True
    text = f"AI {tool}: {'ok' if ok else 'failed'}"
    runtime.hub.emit(msg(E_LOG, level="info" if ok else "warn", text=text))


def _extract_token(authorization: str | None, token: str | None) -> str:
    if token:
        return token
    if authorization and authorization.lower().startswith("bearer "):
        return authorization[7:].strip()
    return ""


def create_app(runtime: Runtime) -> FastAPI:
    config, hub = runtime.config, runtime.hub

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        hub.attach_loop(asyncio.get_running_loop())
        log.info("PC Auto %s listening on %s:%s", __version__, config.host, config.port)
        try:
            from pcauto.server.discovery import Beacon

            runtime.beacon = Beacon({"device": config.device_name, "device_id": config.device_id,
                                     "port": config.port, "version": __version__,
                                     "tls": bool(config.tls_cert)})
            runtime.beacon.start()
        except Exception as exc:
            log.debug("discovery beacon unavailable: %s", exc)
        yield
        if runtime.beacon:
            runtime.beacon.stop()
        if runtime.stream:
            runtime.stream.stop()

    app = FastAPI(title="PC Auto", version=__version__, docs_url="/api/docs",
                  redoc_url=None, lifespan=lifespan)

    def require_token(authorization: str | None = Header(default=None),
                      token: str | None = Query(default=None)) -> str:
        candidate = _extract_token(authorization, token)
        if not hub.auth(candidate):
            raise HTTPException(401, "invalid or missing token")
        return candidate

    # ------------------------------------------------------------------- basics
    @app.get("/", response_class=HTMLResponse)
    async def console() -> str:
        return CONSOLE_HTML

    @app.get("/api/health")
    async def health() -> dict:
        return {"ok": True, "app": "pc-auto", "version": __version__, "state": runtime.agent.state,
                "llm": runtime.agent.llm.enabled}

    @app.get("/api/info")
    async def info() -> dict:
        from pcauto.remote import anydesk

        data = hub.pair_info()
        data["version"] = __version__
        data["stats"] = hub.stats()
        data["gamepad"] = {"backend": runtime.executor.pad.backend_name}
        data["anydesk"] = {"installed": anydesk.find_anydesk() is not None}
        data["power"] = {"wol_mac": (power_mod.status().macs or [""])[0]}
        data["camera"] = runtime.camera.status.to_dict()
        data["features"] = ["power", "camera", "update", "qr", "discovery", "spacedesk"]
        return data

    @app.post("/api/pair")
    async def pair(payload: dict) -> dict:
        code = str(payload.get("code", ""))
        client = str(payload.get("client", "remote"))[:40]
        try:
            token = hub.pair(code, client)
        except PairingError as exc:
            raise HTTPException(403, str(exc)) from exc
        return {"token": token, "device": config.device_name, "ws": "/ws/remote",
                "scope": "admin", "admin": True, "caps": list(ADMIN_CAPS),
                "ai": {"linked": True, "control": bool(runtime.ai.allow_control)}}

    @app.get("/api/state")
    async def state(_token: str = Depends(require_token)) -> dict:
        return {"agent": runtime.agent.snapshot(), "hub": hub.stats()}

    @app.post("/api/command")
    async def command(payload: dict, _token: str = Depends(require_token)) -> dict:
        text = str(payload.get("text", ""))
        mode = str(payload.get("mode", "auto"))
        if payload.get("upload_id"):
            return runtime.handle_upload(str(payload["upload_id"]), payload.get("kind"), text)
        return runtime.submit_prompt(text, mode=mode)

    @app.post("/api/control")
    async def control(payload: dict, _token: str = Depends(require_token)) -> dict:
        action = str(payload.get("action", ""))
        return await _apply_control(action)


    # ------------------------------------------------------------------- power
    @app.get("/api/power")
    async def power_status(_token: str = Depends(require_token)) -> dict:
        return power_mod.status().to_dict()

    @app.post("/api/power")
    async def power_action(payload: dict, _token: str = Depends(require_token)) -> dict:
        """Sleep, hibernate, shut down, restart, lock, log off - or wake another PC.

        Anything that ends the session must be confirmed explicitly: the phone
        sends ``{"action": "sleep", "confirm": true}`` after its own dialog, so a
        stray tap in a pocket cannot power the machine down.
        """
        action = str(payload.get("action", "")).lower().strip()
        confirm = bool(payload.get("confirm"))
        delay = int(payload.get("delay", 0) or 0)

        if action in {"wol", "wake"}:
            mac = str(payload.get("mac", "") or "")
            if not mac:
                mac = (power_mod.status().macs or [""])[0]
            try:
                return {"ok": True, "result": power_mod.wake(mac, str(payload.get("broadcast", "255.255.255.255")),
                                                             int(payload.get("port", 9) or 9))}
            except Exception as exc:
                raise HTTPException(400, str(exc)) from exc

        if action in {"wake_timer", "wake_at"}:
            try:
                result = (power_mod.arm_wake_at(str(payload.get("at", "")))
                          if action == "wake_at"
                          else power_mod.arm_wake_timer(float(payload.get("seconds", 0))))
            except Exception as exc:
                raise HTTPException(400, str(exc)) from exc
            return {"ok": True, "result": result, "status": power_mod.status().to_dict()}

        destructive = action in {"shutdown", "restart", "logoff", "sleep", "hibernate"}
        if destructive and config.guard_mode != "auto" and not confirm:
            raise HTTPException(428, f"{action} needs confirm=true (send it after the user agrees)")
        if destructive and action in {"shutdown", "restart"} and delay <= 0:
            delay = int(payload.get("delay", 15) or 15)   # keep a cancel window
        try:
            result = await asyncio.to_thread(power_mod.run, action, delay)
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc
        hub.emit({"t": "log", "level": "warn", "text": f"power: {action} -> {result}"})
        return {"ok": True, "action": action, "result": result,
                "status": power_mod.status().to_dict()}

    # ------------------------------------------------------------------ camera
    @app.get("/api/camera/status")
    async def camera_status(_token: str = Depends(require_token)) -> dict:
        return runtime.camera.status.to_dict()

    @app.get("/api/camera/frame.jpg")
    async def camera_frame(_token: str = Depends(require_token)) -> Response:
        frame = runtime.camera.latest()
        if not frame:
            raise HTTPException(404, "no camera frame yet - open the Camera tab on the phone")
        return Response(content=frame, media_type="image/jpeg",
                        headers={"Cache-Control": "no-store"})

    @app.post("/api/camera/frame")
    async def camera_push(payload: dict, _token: str = Depends(require_token)) -> dict:
        """Fallback upload path for clients that cannot use the websocket."""
        import base64

        raw = str(payload.get("data", ""))
        if "," in raw[:64]:
            raw = raw.split(",", 1)[1]
        try:
            runtime.camera.push(base64.b64decode(raw), int(payload.get("w", 0) or 0),
                                int(payload.get("h", 0) or 0), source=str(payload.get("source", "phone")))
        except Exception as exc:
            raise HTTPException(400, f"bad frame: {exc}") from exc
        return {"ok": True, "status": runtime.camera.status.to_dict()}

    @app.get("/api/camera/snapshot.jpg")
    async def camera_snapshot(_token: str = Depends(require_token)) -> dict:
        try:
            path = await asyncio.to_thread(runtime.camera.save_snapshot)
        except Exception as exc:
            raise HTTPException(404, str(exc)) from exc
        return {"ok": True, "path": path}

    @app.get("/api/camera/stream.mjpg")
    async def camera_stream(token: str = Query(default="")) -> Response:
        """MJPEG for OBS/VLC/browsers. Token via query string, as players expect."""
        if not hub.auth(token):
            raise HTTPException(401, "invalid or missing token")
        from starlette.responses import StreamingResponse

        return StreamingResponse(runtime.camera.mjpeg_chunks(),
                                 media_type=f"multipart/x-mixed-replace; boundary={BOUNDARY}",
                                 headers={"Cache-Control": "no-store", "Pragma": "no-cache"})

    # --------------------------------------------------------------------- AI
    def _ai_status(token: str = "") -> dict:
        scope = hub.scope_of(token) if token else "admin"
        admin = hub_mod.is_admin(scope)
        return {
            "config": runtime.ai.public(),
            "providers": [{"name": name, "label": preset["label"],
                           "needs_key": preset["needs_key"], "docs": preset["docs"]}
                          for name, preset in ai_mod.PROVIDERS.items()],
            "plugins": runtime.plugins.list(),
            "links": runtime.links.list(),
            "sessions": len(runtime.ai_sessions),
            "enabled": runtime.ai.enabled,
            "allow_shell": bool(config.allow_shell),
            # A paired phone needs no link code: the pairing token is admin.
            "scope": scope,
            "admin": admin,
            "can_control": bool(admin and runtime.ai.allow_control),
            "needs_link": False,
        }

    @app.get("/api/ai")
    async def ai_status(token: str = Depends(require_token)) -> dict:
        return _ai_status(token)

    @app.post("/api/ai/config")
    async def ai_config(payload: dict, token: str = Depends(require_token)) -> dict:
        """Set the provider, model, key or the control switch. The key is write-only."""
        try:
            runtime.ai.update(payload)
        except ai_mod.AIError as exc:
            raise HTTPException(400, str(exc)) from exc
        runtime.ai.save()
        runtime.ai_sessions.clear()
        hub.emit(msg(E_LOG, level="info",
                     text=f"AI configured: {runtime.ai.provider} / {runtime.ai.model or 'default'}"))
        return _ai_status(token)

    @app.post("/api/ai/test")
    async def ai_test(_token: str = Depends(require_token)) -> dict:
        try:
            return await asyncio.to_thread(ai_mod.test_provider, runtime.ai)
        except ai_mod.AIError as exc:
            raise HTTPException(502, str(exc)) from exc

    @app.post("/api/ai/chat")
    async def ai_chat(payload: dict, token: str = Depends(require_token)) -> dict:
        """Talk to the AI. It can run tools on this PC unless control is off."""
        text = str(payload.get("text", "")).strip()
        if not text:
            raise HTTPException(400, "empty message")
        scope = hub.scope_of(token)
        control = payload.get("control")
        if scope == "ai" and not runtime.ai.allow_control:
            control = False
        if scope == "ai" and not _link_allows_control(token):
            control = False
        try:
            result = await asyncio.to_thread(runtime.ai_chat, text, token[:12],
                                             None if control is None else bool(control),
                                             bool(payload.get("reset")))
        except ai_mod.AIError as exc:
            raise HTTPException(502, str(exc)) from exc
        except Exception as exc:
            log.exception("ai chat failed")
            raise HTTPException(500, f"AI failed: {exc}") from exc
        hub.emit(msg(E_LOG, level="info", text=f"AI: {result['reply'][:200]}"))
        return result

    @app.post("/api/ai/reset")
    async def ai_reset(payload: dict, token: str = Depends(require_token)) -> dict:
        runtime.ai_session(token[:12]).reset()
        return {"ok": True}

    @app.post("/api/ai/link")
    async def ai_link(payload: dict, _token: str = Depends(require_token)) -> dict:
        """Create a link for the phone: code, password-protected URL and QR."""
        password = str(payload.get("password", "") or "")
        scope = str(payload.get("scope", "control"))
        ttl = int(payload.get("ttl", 0) or 0)
        name = str(payload.get("name", "phone"))
        addresses = config.lan_addresses() or ["127.0.0.1"]
        host = addresses[0]
        record = runtime.links.create(name=name, scope=scope, password=password, ttl_seconds=ttl)
        deep = qr_mod.ai_link_url(host, config.port, record["code"], password=bool(password))
        web = f"http://{host}:{config.port}/ai/link?code={record['code']}"
        record["deep_link"] = deep
        record["web_link"] = web
        record["qr_png"] = _qr_data_url(deep)
        record["web_qr_png"] = _qr_data_url(web)
        return record

    @app.get("/api/ai/links")
    async def ai_links(_token: str = Depends(require_token)) -> dict:
        return {"links": runtime.links.list()}

    @app.delete("/api/ai/link/{code}")
    async def ai_link_revoke(code: str, _token: str = Depends(require_token)) -> dict:
        return {"ok": runtime.links.revoke(code)}

    @app.post("/api/ai/redeem")
    async def ai_redeem(payload: dict) -> dict:
        """Exchange a link code (and password) for a token. No prior auth needed."""
        code = str(payload.get("code", "")).strip()
        password = str(payload.get("password", "") or "")
        try:
            result = runtime.links.redeem(code, password)
        except links_mod.LinkError as exc:
            raise HTTPException(403, str(exc)) from exc
        hub.issue_token(f"ai-link:{result['name']}", scope="ai", token=result["token"])
        return {**result, "device": config.device_name, "port": config.port,
                "ws": "/ws/remote"}

    @app.get("/api/ai/link/{code}/qr.png")
    async def ai_link_qr(code: str, scale: int = Query(default=6, ge=1, le=20)) -> Response:
        if not qr_mod.available():
            raise HTTPException(501, "QR support needs the 'segno' package")
        record = runtime.links.links.get(code.strip().lower())
        if not record:
            raise HTTPException(404, "unknown link code")
        addresses = config.lan_addresses() or ["127.0.0.1"]
        target = qr_mod.ai_link_url(addresses[0], config.port, record["code"],
                                    password=bool(record.get("password_hash")))
        return Response(content=qr_mod.png(target, scale=scale), media_type="image/png",
                        headers={"Cache-Control": "no-store"})

    @app.get("/ai/link", response_class=HTMLResponse)
    async def ai_link_page(code: str = Query(default="")) -> str:
        """Password-protected page: enter the password, get linked."""
        return _link_page(code, error="", token="")

    @app.post("/ai/link", response_class=HTMLResponse)
    async def ai_link_submit(code: str = Query(default=""), password: str = Query(default="")) -> str:
        try:
            result = runtime.links.redeem(code, password)
        except links_mod.LinkError as exc:
            return _link_page(code, error=str(exc), token="")
        hub.issue_token(f"ai-web:{result['name']}", scope="ai", token=result["token"])
        addresses = config.lan_addresses() or ["127.0.0.1"]
        return _link_page(code, error="", token=result["token"],
                          deep=qr_mod.ai_link_url(addresses[0], config.port, result["code"]))

    @app.get("/api/ai/plugins")
    async def ai_plugins(_token: str = Depends(require_token)) -> dict:
        return {"plugins": runtime.plugins.list(), "schema": runtime.plugins.schema()}

    @app.post("/api/ai/plugins/{name}")
    async def ai_plugin_toggle(name: str, payload: dict, _token: str = Depends(require_token)) -> dict:
        enabled = runtime.plugins.set_enabled(name, bool(payload.get("enabled", True)))
        return {"ok": True, "name": name, "enabled": enabled,
                "plugins": runtime.plugins.list()}

    @app.get("/api/ai/chat/history")
    async def ai_history(token: str = Depends(require_token)) -> dict:
        session = runtime.ai_session(token[:12])
        return {"messages": session.history[-40:]}

    def _link_allows_control(token: str) -> bool:
        for code, record in runtime.links.links.items():
            if record.get("token") == token:
                return str(record.get("scope", "control")) == "control"
        return True

    def _qr_data_url(text: str) -> str:
        if not qr_mod.available():
            return ""
        import base64

        return "data:image/png;base64," + base64.b64encode(qr_mod.png(text, scale=5)).decode()

    def _link_page(code: str, error: str, token: str, deep: str = "") -> str:
        addresses = config.lan_addresses() or ["127.0.0.1"]
        safe_code = (code or "").replace("<", "").replace(">", "")
        if token:
            body = f"""<h1>Linked</h1>
      <p>PC Auto AI access is open in this browser.</p>
      <p class="mono">token: {token}</p>
      <p><a class="button" href="pcauto://ai?host={addresses[0]}&port={config.port}&code={safe_code}">
        Open the PC Auto app</a></p>
      <p class="muted">Keep this tab: the token is the password for the AI.</p>"""
        else:
            body = f"""<h1>PC Auto AI link</h1>
      <p>Code <span class="mono">{safe_code}</span> needs a password.</p>
      <form method="post" action="/ai/link?code={safe_code}">
        <input type="password" name="password" placeholder="link password" autofocus>
        <button class="button" type="submit">Link</button>
      </form>
      <p class="error">{error}</p>"""
        return f"""<!doctype html><html><head><meta charset="utf-8">
    <meta name="viewport" content="width=device-width,initial-scale=1">
    <title>PC Auto AI link</title>
    <style>
      body{{background:#0b0d10;color:#e6e8eb;font:15px/1.5 system-ui,sans-serif;margin:0;padding:32px}}
      h1{{font-size:20px;margin:0 0 16px}} p{{margin:8px 0}}
      .mono{{font-family:ui-monospace,monospace;background:#12151a;padding:6px 8px;border-radius:6px;
             display:inline-block;word-break:break-all}}
      input{{background:#12151a;border:1px solid #2f3640;color:#e6e8eb;padding:10px;border-radius:8px;
             width:min(320px,100%)}}
      .button{{background:#4fc3f7;color:#04121a;border:0;padding:10px 16px;border-radius:8px;
               font-weight:600;text-decoration:none;display:inline-block;margin-top:12px;cursor:pointer}}
      .muted{{color:#8b949e}} .error{{color:#ff6b6b;min-height:1.2em}}
    </style></head><body>{body}</body></html>"""

    # -------------------------------------------------------------- pairing QR
    @app.get("/api/qr.png")
    async def qr_png(scale: int = Query(default=6, ge=1, le=20)) -> Response:
        """QR code for the phone: contains the console URL and the pairing code."""
        info = hub.pair_info()
        addresses = info["addresses"] or ["127.0.0.1"]
        scheme = "https" if info["tls"] else "http"
        url = qr_mod.pair_url(scheme, addresses[0], config.port, code=info["code"])
        if not qr_mod.available():
            raise HTTPException(501, "QR support needs the 'segno' package")
        return Response(content=qr_mod.png(url, scale=scale), media_type="image/png",
                        headers={"Cache-Control": "no-store", "X-Pair-Url": url})

    @app.get("/api/discover")
    async def discover_info(_token: str = Depends(require_token)) -> dict:
        return {"beacon": bool(runtime.beacon), "port": 8766, "magic": "PCAUTO1",
                "device_id": config.device_id, "device": config.device_name,
                "version": __version__}

    # ------------------------------------------------------------------ update
    @app.get("/api/update")
    async def update_check(_token: str = Depends(require_token)) -> dict:
        return await asyncio.to_thread(update_mod.check)

    @app.post("/api/update/apply")
    async def update_apply(payload: dict, _token: str = Depends(require_token)) -> dict:
        """Replace this PCAuto.exe with the newest release and restart into it."""
        relaunch = bool(payload.get("relaunch", True))
        if not bool(payload.get("confirm")):
            raise HTTPException(428, "apply needs confirm=true")
        return await asyncio.to_thread(update_mod.apply, update_mod.DEFAULT_REPO, relaunch)

    @app.get("/api/update/apk")
    async def update_apk(_token: str = Depends(require_token)) -> Response:
        """Serve the newest APK so the phone can install it."""
        manifest = await asyncio.to_thread(update_mod.fetch_manifest)
        path = await asyncio.to_thread(update_mod.fetch_apk, manifest, runtime.update_cache)
        return Response(content=path.read_bytes(), media_type="application/vnd.android.package-archive",
                        headers={"Content-Disposition": f'attachment; filename="{path.name}"'})

    @app.post("/api/update/push")
    async def update_push(payload: dict, _token: str = Depends(require_token)) -> dict:
        """Tell every connected phone that a newer APK is published."""
        check = await asyncio.to_thread(update_mod.check)
        if not check.get("ok"):
            raise HTTPException(502, check.get("error", "update check failed"))
        message = msg(E_UPDATE, version=check.get("latest", ""), current=check.get("current", ""),
                      url="/api/update/apk", notes=check.get("notes", ""),
                      update_available=check.get("update_available", False))
        hub.emit(message)
        return {"ok": True, "pushed": len(hub.remotes), **check}

    # --------------------------------------------------------------- spacedesk
    @app.get("/api/remote/spacedesk")
    async def spacedesk_status(_token: str = Depends(require_token)) -> dict:
        from pcauto.remote import spacedesk

        return spacedesk.status().to_dict()

    @app.post("/api/remote/spacedesk")
    async def spacedesk_control(payload: dict, _token: str = Depends(require_token)) -> dict:
        from pcauto.remote import spacedesk

        return await asyncio.to_thread(spacedesk.control, str(payload.get("action", "status")))

    # ---------------------------------------------------------------- gamepad
    @app.get("/api/gamepad")
    async def gamepad_status(_token: str = Depends(require_token)) -> dict:
        return runtime.executor.pad.status()

    @app.post("/api/gamepad")
    async def gamepad_action(payload: dict, _token: str = Depends(require_token)) -> dict:
        """Direct pad control from the phone: {button|dpad|stick|trigger|reset}."""
        kind = str(payload.get("kind", payload.get("type", "button"))).lower()
        params = {k: v for k, v in payload.items() if k not in {"kind", "type"}}
        try:
            action = Action.from_dict({"type": f"pad_{kind}", **params})
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc
        try:
            result = runtime.executor.execute(action)
        except Exception as exc:
            raise HTTPException(400, str(exc)) from exc
        return {"ok": True, "result": result, "state": runtime.executor.pad.status()}

    @app.post("/api/gamepad/profile")
    async def gamepad_profile(file: UploadFile = File(...), name: str | None = Query(default=None),
                              _token: str = Depends(require_token)) -> dict:
        """Upload a Virtual Controller .vcd (or PC Auto .json) profile and activate it."""
        raw = await file.read()
        if len(raw) > 2 * 1024 * 1024:
            raise HTTPException(413, "profile too large")
        text = raw.decode("utf-8", errors="replace")
        label = name or Path(file.filename or "profile.vcd").stem
        try:
            profile = (PadProfile.from_dict(json.loads(text))
                       if (file.filename or "").lower().endswith(".json")
                       else PadProfile.from_vcd(text, name=label))
        except Exception as exc:
            raise HTTPException(400, f"cannot parse profile: {exc}") from exc
        result = runtime.executor.pad.apply_profile(profile)
        return {"ok": True, "result": result, "profile": profile.to_dict()}

    # ----------------------------------------------------------------- remote
    @app.get("/api/remote/anydesk")
    async def anydesk_status(_token: str = Depends(require_token)) -> dict:
        from pcauto.remote import anydesk

        return anydesk.status()

    @app.post("/api/remote/anydesk")
    async def anydesk_start(payload: dict, _token: str = Depends(require_token)) -> dict:
        """Start AnyDesk, optionally set an unattended password, return ID + password."""
        from pcauto.remote import anydesk

        action = str(payload.get("action", "start")).lower()
        if action == "status":
            return anydesk.status()
        password = str(payload.get("password", "") or "")
        if not password:
            password = "".join(secrets.choice("23456789abcdefghjkmnpqrstuvwxyz") for _ in range(10))
        info = anydesk.prepare(password=password, start=True)
        if not info.get("installed"):
            return info
        hub.broadcast({"t": "log", "level": "info",
                       "text": f"AnyDesk ready: id {info.get('id') or 'unknown'}"})
        return info

    # ------------------------------------------------------------------ uploads
    @app.post("/api/upload")
    async def upload(file: UploadFile = File(...), kind: str | None = Query(default=None),
                     _token: str = Depends(require_token)) -> dict:
        upload_id = uuid.uuid4().hex[:12]
        safe_name = Path(file.filename or "upload.bin").name
        target = runtime.config.uploads / f"{upload_id}_{safe_name}"
        size = 0
        with target.open("wb") as handle:
            while chunk := await file.read(1 << 20):
                size += len(chunk)
                if size > 512 * 1024 * 1024:
                    handle.close()
                    target.unlink(missing_ok=True)
                    raise HTTPException(413, "file too large")
                handle.write(chunk)
        suffix = target.suffix.lower()
        if kind is None:
            if suffix in {".pcascript", ".json", ".txt", ".ps1", ".bat"}:
                kind = "script"
            elif suffix in {".mp4", ".mov", ".mkv", ".webm", ".avi", ".gif"}:
                kind = "video"
            else:
                kind = "text"
        runtime.uploads[upload_id] = {"path": str(target), "kind": kind, "name": safe_name,
                                      "size": size, "ts": time.time()}
        log.info("upload %s (%s, %s bytes)", safe_name, kind, size)
        return {"upload_id": upload_id, "kind": kind, "name": safe_name, "size": size}

    @app.get("/api/screenshot.jpg")
    async def screenshot(_token: str = Depends(require_token)) -> Response:
        image = runtime.capture.grab()
        jpeg, _w, _h = encode_jpeg(image, 80, 1600)
        return Response(content=jpeg, media_type="image/jpeg")

    @app.get("/api/script/{name}")
    async def get_script(name: str, _token: str = Depends(require_token)) -> JSONResponse:
        path = runtime.config.uploads / Path(name).name
        if not path.exists():
            raise HTTPException(404, "not found")
        try:
            script = load_script(path)
        except Exception as exc:
            raise HTTPException(400, str(exc)) from exc
        return JSONResponse(script.to_dict())

    # -------------------------------------------------------------------- state
    async def _apply_control(action: str) -> dict:
        agent = runtime.agent
        if action == "start":
            agent.resume()
            if agent.state == "idle" and agent.tasks:
                agent.submit(agent.tasks[-1].goal, source=agent.tasks[-1].source)
            return {"state": agent.state}
        if action == "pause":
            agent.pause()
            return {"state": agent.state}
        if action == "stop":
            agent.stop()
            runtime.executor.stop()
            return {"state": agent.state}
        if action == "takeover":
            agent.takeover()
            return {"state": agent.state}
        if action in {"approve", "deny"}:
            resolved = runtime.executor.guard.resolve_any(action == "approve")
            if agent.state == "waiting_approval" and action == "approve":
                agent.resume()
            return {"state": agent.state, "resolved": resolved}
        raise HTTPException(400, f"unknown control action {action}")

    # ---------------------------------------------------------------- websocket
    @app.websocket("/ws/remote")
    async def ws_remote(websocket: WebSocket, token: str = Query(default="")) -> None:
        if not hub.auth(token):
            await websocket.close(code=4401)
            return
        await websocket.accept()
        hub.remotes.add(websocket)
        log.info("remote connected (%s total)", len(hub.remotes))
        streamer = None
        if runtime.transcriber.available:
            streamer = StreamingTranscriber(runtime.transcriber,
                                            on_text=lambda text: _on_voice_text(text, websocket))
        try:
            await websocket.send_text(json.dumps(msg(E_STATE, state=runtime.agent.state)))
            await hub.send_meta(websocket)
            await websocket.send_text(json.dumps(msg(E_LOG, level="info",
                                                     text=f"PC Auto {__version__} ready")))
            while True:
                message = await websocket.receive()
                if message.get("type") == "websocket.disconnect":
                    break
                if message.get("bytes") is not None:
                    payload = message["bytes"]
                    if streamer is not None:
                        try:
                            streamer.feed(payload)
                        except Exception as exc:
                            log.debug("audio feed failed: %s", exc)
                    continue
                raw = message.get("text")
                if raw is None:
                    continue
                try:
                    data = json.loads(raw)
                except json.JSONDecodeError:
                    continue
                await _handle_remote_message(data, websocket)
        except WebSocketDisconnect:
            pass
        except Exception as exc:
            log.warning("remote connection error: %s", exc)
        finally:
            hub.remotes.discard(websocket)
            log.info("remote disconnected (%s left)", len(hub.remotes))

    def _on_voice_text(text: str, websocket: WebSocket) -> None:
        runtime.agent.say(text)
        hub.emit(msg(E_LOG, level="user", text=f"voice: {text}"))

    async def _handle_remote_message(data: dict, websocket: WebSocket) -> None:
        kind = str(data.get("t", ""))
        try:
            if kind == C_PROMPT:
                text = str(data.get("text", ""))
                mode = str(data.get("mode", "auto"))
                if data.get("upload_id"):
                    result = await asyncio.to_thread(runtime.handle_upload, str(data["upload_id"]),
                                                     data.get("kind"), text)
                else:
                    result = runtime.submit_prompt(text, mode=mode, source=str(data.get("source", "prompt")))
                await websocket.send_text(json.dumps(msg(E_LOG, level="info",
                                                         text=f"task queued: {result.get('task_id')}")))
            elif kind == C_VOICE_TEXT:
                runtime.agent.say(str(data.get("text", "")))
            elif kind == C_CONTROL:
                await _apply_control(str(data.get("action", "")))
            elif kind == C_UPLOAD:
                result = await asyncio.to_thread(runtime.handle_upload, str(data.get("upload_id", "")),
                                                 data.get("kind"), data.get("text"))
                await websocket.send_text(json.dumps(msg(E_LOG, level="info", text=f"upload queued: {result}")))
            elif kind == C_ANNOTATE:
                shape = data.get("shape") or {}
                if runtime.hud:
                    runtime.hud.annotate(shape)
                hub.emit(msg(E_LOG, level="debug", text=f"annotation: {shape.get('kind', 'shape')}"))
            elif kind == C_TAP:
                x, y = int(data.get("x", 0)), int(data.get("y", 0))
                await asyncio.to_thread(runtime.executor.execute, Action.make("click", x=x, y=y))
                hub.emit(msg(E_LOG, level="debug", text=f"remote tap at {x},{y}"))
            elif kind == C_CAMERA:
                import base64

                raw = str(data.get("data", ""))
                if "," in raw[:64]:
                    raw = raw.split(",", 1)[1]
                try:
                    runtime.camera.push(base64.b64decode(raw), int(data.get("w", 0) or 0),
                                        int(data.get("h", 0) or 0),
                                        source=str(data.get("source", "phone")))
                except Exception as exc:
                    log.debug("camera frame rejected: %s", exc)
            elif kind == C_POWER:
                action = str(data.get("action", "")).lower()
                confirm = bool(data.get("confirm"))
                if action in {"shutdown", "restart", "logoff", "sleep", "hibernate"} and \
                        config.guard_mode != "auto" and not confirm:
                    await websocket.send_text(json.dumps(msg(
                        E_ERROR, text=f"{action} needs confirmation from the app")))
                else:
                    result = await asyncio.to_thread(power_mod.run, action,
                                                     int(data.get("delay", 0) or 0))
                    await websocket.send_text(json.dumps(msg(E_LOG, level="warn",
                                                             text=f"power: {action} -> {result}")))
            elif kind == C_PING:
                await websocket.send_text(json.dumps(msg(E_PONG, echo=data.get("ts"))))
            else:
                await websocket.send_text(json.dumps(msg(E_ERROR, text=f"unknown message type {kind}")))
        except HTTPException as exc:
            await websocket.send_text(json.dumps(msg(E_ERROR, text=str(exc.detail))))
        except Exception as exc:
            log.exception("failed to handle remote message")
            await websocket.send_text(json.dumps(msg(E_ERROR, text=str(exc))))

    @app.websocket("/ws/desktop")
    async def ws_desktop(websocket: WebSocket, token: str = Query(default="")) -> None:
        if not hub.auth(token):
            await websocket.close(code=4401)
            return
        await websocket.accept()
        hub.desktops.add(websocket)
        try:
            while True:
                await websocket.receive_text()
        except Exception:
            pass
        finally:
            hub.desktops.discard(websocket)

    @app.get("/api/upload/{upload_id}")
    async def upload_info(upload_id: str, _token: str = Depends(require_token)) -> dict:
        record = runtime.uploads.get(upload_id)
        if not record:
            raise HTTPException(404, "unknown upload")
        return record

    return app


def build_stream(runtime: Runtime) -> FrameStream:
    return FrameStream(runtime.capture, on_frame=runtime.hub.publish_frame,
                       fps=runtime.config.fps, max_width=runtime.config.max_width,
                       quality=runtime.config.quality)


def _quiet_event_loop_policy() -> None:
    """Clients dropping keep-alive sockets make the Proactor loop log tracebacks."""
    import asyncio

    def handler(loop: Any, context: dict[str, Any]) -> None:
        exc = context.get("exception")
        if isinstance(exc, (ConnectionResetError, BrokenPipeError, ConnectionAbortedError)):
            return
        loop.default_exception_handler(context)

    class QuietPolicy(asyncio.DefaultEventLoopPolicy):
        def new_event_loop(self) -> Any:
            loop = super().new_event_loop()
            loop.set_exception_handler(handler)
            return loop

    asyncio.set_event_loop_policy(QuietPolicy())


def serve(runtime: Runtime, block: bool = True) -> Any:
    """Run uvicorn with the PC Auto app."""
    import uvicorn

    app = create_app(runtime)
    config = uvicorn.Config(
        app,
        host=runtime.config.host,
        port=runtime.config.port,
        log_level="warning",
        ws_ping_interval=20,
        ws_ping_timeout=20,
        access_log=False,
        ssl_certfile=runtime.config.tls_cert or None,
        ssl_keyfile=runtime.config.tls_key or None,
    )
    _quiet_event_loop_policy()
    server = uvicorn.Server(config)
    if block:
        server.run()
    else:
        import threading

        thread = threading.Thread(target=server.run, name="pcauto-http", daemon=True)
        thread.start()
    return server
