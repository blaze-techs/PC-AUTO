"""Screen capture: low-latency grab, JPEG encode and change detection.

Skydive's speed comes from streaming the desktop continuously instead of asking
for one screenshot per step.  The same idea is used here:

* one background thread grabs frames as fast as the display allows,
* identical frames are dropped (hash of a 32x18 thumbnail),
* JPEG quality adapts to the measured send time, and
* the model receives a downscaled copy on demand, never the full frame.
"""
from __future__ import annotations

import io
import logging
import threading
import time
from dataclasses import dataclass

log = logging.getLogger(__name__)

try:  # Pillow is a hard requirement, mss is preferred but optional
    from PIL import Image, ImageGrab
except Exception:  # pragma: no cover
    Image = None  # type: ignore
    ImageGrab = None  # type: ignore


@dataclass
class Frame:
    image: object  # PIL.Image.Image
    width: int
    height: int
    seq: int
    ts: float


class ScreenCapture:
    """Grabs the primary (or virtual) desktop."""

    def __init__(self, monitor: int = 0, region: tuple[int, int, int, int] | None = None) -> None:
        self.monitor = monitor
        self.region = region
        self._mss = None
        self._lock = threading.Lock()
        self._last_error = ""
        try:
            import mss  # type: ignore

            self._mss = mss.mss()
        except Exception as exc:  # pragma: no cover - platform dependent
            log.info("mss unavailable (%s), falling back to PIL ImageGrab", exc)

    def close(self) -> None:
        if self._mss is not None:
            try:
                self._mss.close()
            except Exception:
                pass
            self._mss = None

    def grab(self):
        """Return a PIL RGB image of the desktop."""
        if Image is None:  # pragma: no cover
            raise RuntimeError("Pillow is required for screen capture")
        if self._mss is not None:
            with self._lock:
                monitors = self._mss.monitors
                idx = self.monitor if self.monitor < len(monitors) else 0
                shot = self._mss.grab(monitors[idx])
                img = Image.frombytes("RGB", shot.size, shot.bgra, "raw", "BGRX")
            if self.region:
                img = img.crop(self.region)
            return img
        img = ImageGrab.grab(all_screens=True)  # type: ignore[union-attr]
        if self.region:
            img = img.crop(self.region)
        return img.convert("RGB")

    def size(self) -> tuple[int, int]:
        try:
            return self.grab().size
        except Exception as exc:  # pragma: no cover
            self._last_error = str(exc)
            return 0, 0


def encode_jpeg(image, quality: int = 70, max_width: int | None = None) -> tuple[bytes, int, int]:
    img = image
    if max_width and img.width > max_width:
        ratio = max_width / img.width
        img = img.resize((max_width, max(1, int(img.height * ratio))), Image.BILINEAR)
    buf = io.BytesIO()
    img.save(buf, format="JPEG", quality=int(quality), optimize=False, subsampling=2)
    return buf.getvalue(), img.width, img.height


def encode_png(image, max_width: int | None = None) -> bytes:
    img = image
    if max_width and img.width > max_width:
        ratio = max_width / img.width
        img = img.resize((max_width, max(1, int(img.height * ratio))), Image.BILINEAR)
    buf = io.BytesIO()
    img.save(buf, format="PNG", compress_level=3)
    return buf.getvalue()


def fingerprint(image) -> int:
    """Cheap perceptual hash used to skip unchanged frames."""
    small = image.convert("L").resize((32, 18), Image.BILINEAR)
    data = small.tobytes()
    return hash(data)


def changed(a: int, b: int) -> bool:
    return a != b


class FrameStream:
    """Continuously captures frames and hands them to a callback.

    ``on_frame(payload, meta)`` receives an already-encoded JPEG with the
    protocol header applied by the caller, plus ``{"w","h","quality","seq"}``.
    """

    def __init__(self, capture: ScreenCapture, on_frame, fps: float = 12.0,
                 max_width: int = 1600, quality: int = 70, keepalive: float = 2.0) -> None:
        self.capture = capture
        self.on_frame = on_frame
        self.fps = fps
        self.max_width = max_width
        self.quality = quality
        self.keepalive = keepalive
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self.seq = 0
        self.last_fp: int | None = None
        self.frames_sent = 0
        self.frames_dropped = 0
        self.last_encode_ms = 0.0
        self.paused = threading.Event()
        self._last_error = ""
        self._last_failure = 0.0

    def _report_failure(self, exc: Exception) -> None:
        """Log a capture error once per 30 s; Wine and locked desktops fail every frame."""
        now = time.time()
        message = str(exc)
        if message != self._last_error or now - self._last_failure > 30:
            log.warning("capture failed: %s", message)
            self._last_error = message
            self._last_failure = now

    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, name="pcauto-frames", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._thread:
            self._thread.join(timeout=2)

    def _run(self) -> None:
        period = 1.0 / max(self.fps, 0.5)
        last_sent = 0.0
        while not self._stop.is_set():
            t0 = time.perf_counter()
            if self.paused.is_set():
                time.sleep(0.05)
                continue
            try:
                img = self.capture.grab()
            except Exception as exc:
                self._report_failure(exc)
                time.sleep(0.2)
                continue
            self._last_error = ""
            fp = fingerprint(img)
            now = time.perf_counter()
            is_new = self.last_fp is None or changed(fp, self.last_fp)
            if not is_new and (now - last_sent) < self.keepalive:
                self.frames_dropped += 1
                time.sleep(max(0.0, period - (time.perf_counter() - t0)))
                continue

            enc0 = time.perf_counter()
            jpeg, w, h = encode_jpeg(img, self.quality, self.max_width)
            self.last_encode_ms = (time.perf_counter() - enc0) * 1000
            self.seq += 1
            self.last_fp = fp
            last_sent = now
            meta = {"w": w, "h": h, "quality": self.quality, "seq": self.seq,
                    "full_w": img.width, "full_h": img.height, "mode": "key"}
            try:
                self.on_frame(jpeg, meta)
                self.frames_sent += 1
            except Exception as exc:  # pragma: no cover
                log.debug("frame sink failed: %s", exc)
            time.sleep(max(0.0, period - (time.perf_counter() - t0)))
