"""Connection hub: pairing, token auth and fan-out of frames/events.

The hub is the only place that knows about connected clients.  Agent code calls
:meth:`Hub.emit` from any thread; the hub marshals it onto the asyncio loop.
"""
from __future__ import annotations

import asyncio
import hmac
import json
import logging
import secrets
import time
from collections import deque
from typing import Any

from pcauto.config import Config
from pcauto.protocol import E_FRAME_META, encode_frame, msg

log = logging.getLogger(__name__)

# `admin` is what /api/pair hands out (the code printed by PCAuto.exe); `remote`
# is the historical name for the same thing. An `ai` link token is not admin.
ADMIN_SCOPES = ("admin", "remote")


def is_admin(scope: str) -> bool:
    return scope in ADMIN_SCOPES


class PairingError(Exception):
    pass


class Hub:
    def __init__(self, config: Config) -> None:
        self.config = config
        self.tokens: dict[str, dict] = config.load_tokens()
        self.pairing_code = config.new_pairing_code()
        self.remotes: set[Any] = set()
        self.desktops: set[Any] = set()
        self.loop: asyncio.AbstractEventLoop | None = None
        self.agent = None
        self.executor = None
        self.hud = None
        self._attempts: deque[float] = deque(maxlen=40)
        self.frames_sent = 0
        self.bytes_sent = 0
        self.frames_dropped = 0
        self._frame_pending = False
        self.last_meta: dict = {}
        self.started = time.time()

    # ------------------------------------------------------------------ wiring
    def bind(self, agent=None, executor=None, hud=None) -> None:
        self.agent = agent
        self.executor = executor
        self.hud = hud

    def attach_loop(self, loop: asyncio.AbstractEventLoop) -> None:
        self.loop = loop

    # ------------------------------------------------------------------ tokens
    def pair(self, code: str, client: str = "remote") -> str:
        now = time.time()
        self._attempts.append(now)
        recent = [t for t in self._attempts if now - t < 60]
        if len(recent) > 12:
            raise PairingError("too many pairing attempts, wait a minute")
        if not hmac.compare_digest(str(code).strip(), str(self.pairing_code)):
            raise PairingError("wrong pairing code")
        token = secrets.token_urlsafe(32)
        # A pairing code from PCAuto.exe grants full admin: no second link step.
        self.tokens[token] = {"client": client, "created": now, "scope": "admin",
                              "admin": True, "device": self.config.device_name}
        self.config.save_tokens(self.tokens)
        log.info("paired new client: %s", client)
        return token

    def issue_token(self, client: str, scope: str = "ai", token: str | None = None) -> str:
        """Register an AI link token so it works like any other credential."""
        value = token or secrets.token_urlsafe(32)
        self.tokens[value] = {"client": client, "created": time.time(), "scope": scope,
                              "admin": scope in ADMIN_SCOPES,
                              "device": self.config.device_name}
        self.config.save_tokens(self.tokens)
        return value

    def revoke(self, token: str) -> bool:
        if token in self.tokens:
            del self.tokens[token]
            self.config.save_tokens(self.tokens)
            return True
        return False

    def auth(self, token: str | None, scope: str | None = None) -> bool:
        if not token:
            return False
        for known, record in self.tokens.items():
            if hmac.compare_digest(token, known):
                if scope is None:
                    return True
                granted = str((record or {}).get("scope") or "admin")
                # An admin token satisfies every scope; a link token only its own.
                return granted in ADMIN_SCOPES or scope == granted
        return False

    def scope_of(self, token: str | None) -> str:
        if not token:
            return ""
        for known, record in self.tokens.items():
            if hmac.compare_digest(token, known):
                return str((record or {}).get("scope") or "admin")
        return ""

    def rotate_code(self) -> str:
        if not self.config.pairing_code:
            self.pairing_code = self.config.new_pairing_code()
        return self.pairing_code

    # ------------------------------------------------------------------ output
    def emit(self, message: dict) -> None:
        """Thread-safe broadcast to every connected remote."""
        if not self.remotes or self.loop is None:
            return
        try:
            asyncio.run_coroutine_threadsafe(self._broadcast(message), self.loop)
        except RuntimeError:
            pass

    async def _broadcast(self, message: dict) -> None:
        payload = json.dumps(message, separators=(",", ":"), default=str)
        await self._send_many(self.remotes, payload)

    async def _send_many(self, clients: set[Any], payload: str) -> None:
        dead = []
        for client in list(clients):
            try:
                await client.send_text(payload)
            except Exception:
                dead.append(client)
        for client in dead:
            clients.discard(client)

    def publish_frame(self, jpeg: bytes, meta: dict) -> None:
        """Called by :class:`pcauto.core.capture.FrameStream`."""
        if not self.remotes or self.loop is None:
            return
        self.frames_sent += 1
        self.bytes_sent += len(jpeg)
        self.last_meta = meta
        payload = encode_frame(meta.get("seq", self.frames_sent), meta.get("w", 0), meta.get("h", 0),
                               meta.get("quality", 0), jpeg, meta.get("mode", "key"))
        if self._frame_pending:
            # The previous frame is still being written to a slow client. Live
            # video should drop frames, not queue them: queuing here is what
            # used to pile up megabytes per second when a phone lagged behind.
            self.frames_dropped += 1
            return
        self._frame_pending = True
        try:
            future = asyncio.run_coroutine_threadsafe(self._send_binary(payload), self.loop)
            future.add_done_callback(lambda _f: setattr(self, "_frame_pending", False))
        except RuntimeError:
            self._frame_pending = False

    async def _send_binary(self, payload: bytes) -> None:
        dead = []
        for client in list(self.remotes):
            try:
                await client.send_bytes(payload)
            except Exception:
                dead.append(client)
        for client in dead:
            self.remotes.discard(client)

    async def send_meta(self, websocket) -> None:
        meta = dict(self.last_meta)
        meta.setdefault("fps", self.config.fps)
        try:
            await websocket.send_text(json.dumps(msg(E_FRAME_META, **meta), default=str))
        except Exception:
            pass

    # ------------------------------------------------------------------- stats
    def stats(self) -> dict:
        return {
            "remotes": len(self.remotes),
            "desktops": len(self.desktops),
            "frames_sent": self.frames_sent,
            "frames_dropped": self.frames_dropped,
            "megabytes": round(self.bytes_sent / 1_048_576, 2),
            "uptime_s": round(time.time() - self.started, 1),
            "paired_devices": len(self.tokens),
        }

    def pair_info(self) -> dict:
        return {
            "device": self.config.device_name,
            "code": self.pairing_code,
            "port": self.config.port,
            "addresses": self.config.lan_addresses(),
            "tls": bool(self.config.tls_cert and self.config.tls_key),
            "version": 1,
        }
