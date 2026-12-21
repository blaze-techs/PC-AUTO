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
        self.tokens[token] = {"client": client, "created": now,
                              "device": self.config.device_name}
        self.config.save_tokens(self.tokens)
        log.info("paired new client: %s", client)
        return token

    def revoke(self, token: str) -> bool:
        if token in self.tokens:
            del self.tokens[token]
            self.config.save_tokens(self.tokens)
            return True
        return False

    def auth(self, token: str | None) -> bool:
        if not token:
            return False
        return any(hmac.compare_digest(token, known) for known in self.tokens)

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
        try:
            asyncio.run_coroutine_threadsafe(self._send_binary(payload), self.loop)
        except RuntimeError:
            pass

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
