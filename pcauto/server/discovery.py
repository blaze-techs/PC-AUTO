"""LAN beacon: lets the phone list nearby PCs instead of typing an IP.

One UDP socket on port 8766 does both jobs:

* every few seconds the PC broadcasts ``PCAUTO1 HELLO {...json...}``;
* a phone broadcasts ``PCAUTO1 DISCOVER`` and gets ``HELLO`` back immediately.

Payloads are JSON in the packet body so new fields can be added without
breaking older apps.
"""
from __future__ import annotations

import json
import logging
import socket
import threading
import time

log = logging.getLogger(__name__)

PORT = 8766
MAGIC = "PCAUTO1"
HELLO_INTERVAL = 3.0


class Beacon:
    def __init__(self, info: dict, port: int = PORT, interval: float = HELLO_INTERVAL) -> None:
        self.info = info
        self.port = port
        self.interval = interval
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._sock: socket.socket | None = None

    def _payload(self) -> bytes:
        body = {"t": "hello", **self.info}
        return f"{MAGIC} {json.dumps(body)}".encode()

    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        try:
            sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
            sock.bind(("", self.port))
            sock.settimeout(1.0)
        except OSError as exc:
            log.warning("discovery beacon disabled: %s", exc)
            return
        self._sock = sock
        self._thread = threading.Thread(target=self._loop, name="pcauto-beacon", daemon=True)
        self._thread.start()
        log.info("discovery beacon on udp/%s", self.port)

    def _loop(self) -> None:
        assert self._sock is not None
        last_hello = 0.0
        while not self._stop.is_set():
            now = time.time()
            try:
                if now - last_hello >= self.interval:
                    self._sock.sendto(self._payload(), ("255.255.255.255", self.port))
                    last_hello = now
                data, addr = self._sock.recvfrom(2048)
            except socket.timeout:
                continue
            except OSError:
                break
            text = data.decode("utf-8", "replace")
            if not text.startswith(MAGIC):
                continue
            if "DISCOVER" in text:
                try:
                    self._sock.sendto(self._payload(), addr)
                except OSError:
                    pass

    def stop(self) -> None:
        self._stop.set()
        if self._sock:
            try:
                self._sock.close()
            except OSError:
                pass
        if self._thread:
            self._thread.join(timeout=2.0)


def discover(timeout: float = 2.5, port: int = PORT) -> list[dict]:
    """Client side (tests, CLI): listen for PCs broadcasting on the LAN."""
    found: dict[str, dict] = {}
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        sock.settimeout(0.4)
        try:
            sock.bind(("", 0))
            sock.sendto(f"{MAGIC} DISCOVER".encode(), ("255.255.255.255", port))
        except OSError as exc:
            log.debug("discover send failed: %s", exc)
        deadline = time.time() + timeout
        while time.time() < deadline:
            try:
                data, addr = sock.recvfrom(2048)
            except socket.timeout:
                continue
            except OSError:
                break
            text = data.decode("utf-8", "replace")
            if not text.startswith(MAGIC):
                continue
            try:
                body = json.loads(text[len(MAGIC):].strip())
            except json.JSONDecodeError:
                continue
            body.setdefault("ip", addr[0])
            found[body.get("device_id") or addr[0]] = body
    return list(found.values())
