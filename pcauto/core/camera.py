"""Turn the phone into a camera source for the PC.

The phone sends JPEG frames over the existing remote WebSocket; this module
keeps the newest one and republishes it in the shapes desktop software
understands:

``GET /api/camera/frame.jpg``     latest still, for the agent or a snapshot
``GET /api/camera/stream.mjpg``   endless MJPEG stream - point OBS ("Media
                                  Source"), VLC, Zoom-with-OBS or a browser at it
``GET /api/camera/status``        has_frame / size / fps, for the phone UI

A real virtual-webcam device would need a signed DirectShow filter, so the
MJPEG URL is the supported route; OBS's "Virtual Camera" then turns it into a
camera for any app.
"""
from __future__ import annotations

import io
import logging
import threading
import time
from collections import deque
from dataclasses import dataclass, field
from pathlib import Path

log = logging.getLogger(__name__)

BOUNDARY = "pcauto-frame"


@dataclass
class CameraStatus:
    frames: int = 0
    bytes: int = 0
    width: int = 0
    height: int = 0
    last_ts: float = 0.0
    source: str = ""
    recent: deque = field(default_factory=lambda: deque(maxlen=120))

    @property
    def fps(self) -> float:
        now = time.time()
        recent = [ts for ts in self.recent if now - ts < 5.0]
        if len(recent) < 2:
            return 0.0
        span = recent[-1] - recent[0]
        return round((len(recent) - 1) / span, 1) if span > 0 else 0.0

    def to_dict(self) -> dict:
        return {
            "has_frame": bool(self.last_ts),
            "frames": self.frames,
            "bytes": self.bytes,
            "width": self.width,
            "height": self.height,
            "fps": self.fps,
            "age_seconds": round(time.time() - self.last_ts, 1) if self.last_ts else None,
            "source": self.source,
            "stream_url": "/api/camera/stream.mjpg",
            "frame_url": "/api/camera/frame.jpg",
        }


class PhoneCamera:
    """Latest-frame buffer fed by the phone, drained by desktop consumers."""

    def __init__(self, save_dir: Path | None = None) -> None:
        self._lock = threading.Lock()
        self._frame: bytes = b""
        self.status = CameraStatus()
        self.save_dir = save_dir
        self._recording = False
        self._recorded: list[bytes] = []

    # ---------------------------------------------------------------- ingest
    def push(self, jpeg: bytes, width: int = 0, height: int = 0, source: str = "phone") -> None:
        if not jpeg:
            return
        now = time.time()
        with self._lock:
            self._frame = jpeg
            self.status.frames += 1
            self.status.bytes += len(jpeg)
            self.status.last_ts = now
            self.status.recent.append(now)
            if width:
                self.status.width = width
            if height:
                self.status.height = height
            self.status.source = source
            if self._recording and len(self._recorded) < 900:
                self._recorded.append(jpeg)

    # ---------------------------------------------------------------- consume
    def latest(self) -> bytes:
        with self._lock:
            return self._frame

    def snapshot(self):
        """Return the newest frame as a PIL image (``None`` when idle)."""
        frame = self.latest()
        if not frame:
            return None
        try:
            from PIL import Image

            return Image.open(io.BytesIO(frame)).convert("RGB")
        except Exception as exc:
            log.debug("camera frame decode failed: %s", exc)
            return None

    def save_snapshot(self, path: Path | None = None) -> str:
        frame = self.latest()
        if not frame:
            raise RuntimeError("no camera frame yet - start the camera on the phone")
        target = Path(path) if path else (self.save_dir or Path.cwd()) / f"camera-{int(time.time())}.jpg"
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(frame)
        return str(target)

    def start_recording(self) -> None:
        with self._lock:
            self._recording = True
            self._recorded = []

    def stop_recording(self, path: Path) -> str:
        """Write the buffered frames as an animated GIF (no extra deps)."""
        with self._lock:
            self._recording = False
            frames = list(self._recorded)
            self._recorded = []
        if not frames:
            raise RuntimeError("nothing recorded")
        from PIL import Image

        images = []
        for jpeg in frames:
            try:
                images.append(Image.open(io.BytesIO(jpeg)).convert("RGB"))
            except Exception:
                continue
        if not images:
            raise RuntimeError("recorded frames could not be decoded")
        path.parent.mkdir(parents=True, exist_ok=True)
        images[0].save(path, save_all=True, append_images=images[1:], duration=100, loop=0)
        return str(path)

    def mjpeg_chunks(self, fps: float = 15.0, timeout: float = 30.0):
        """Yield multipart MJPEG chunks until frames stop arriving."""
        interval = 1.0 / max(1.0, fps)
        last_seen = b""
        idle_since = time.time()
        while True:
            frame = self.latest()
            if frame and frame is not last_seen:
                last_seen = frame
                idle_since = time.time()
                yield (f"--{BOUNDARY}\r\nContent-Type: image/jpeg\r\n"
                       f"Content-Length: {len(frame)}\r\n\r\n").encode() + frame + b"\r\n"
            elif time.time() - idle_since > timeout:
                return
            else:
                time.sleep(interval)
