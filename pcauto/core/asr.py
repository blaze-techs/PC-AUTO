"""Speech-to-text for voice control.

Two interchangeable engines:

* ``faster-whisper`` (local, offline, needs ``pip install faster-whisper``)
* OpenAI ``/audio/transcriptions`` (no local model, needs an API key)

Audio arrives as raw PCM16 mono @16 kHz from the phone or the PC microphone.
:class:`StreamingTranscriber` adds a simple energy VAD so a command is
transcribed as soon as the speaker stops.
"""
from __future__ import annotations

import io
import json
import logging
import os
import struct
import tempfile
import urllib.request
import wave
from collections import deque
from typing import Callable

log = logging.getLogger(__name__)

SAMPLE_RATE = 16000


def pcm_to_wav(pcm: bytes, sample_rate: int = SAMPLE_RATE, channels: int = 1) -> bytes:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as handle:
        handle.setnchannels(channels)
        handle.setsampwidth(2)
        handle.setframerate(sample_rate)
        handle.writeframes(pcm)
    return buf.getvalue()


def rms(pcm: bytes) -> float:
    if len(pcm) < 2:
        return 0.0
    count = len(pcm) // 2
    samples = struct.unpack(f"<{count}h", pcm[: count * 2])
    if not samples:
        return 0.0
    return (sum(s * s for s in samples) / count) ** 0.5


class Transcriber:
    """Batch transcriber with automatic engine selection."""

    def __init__(self, model_size: str = "base", api_key: str = "", base_url: str = "https://api.openai.com/v1",
                 model: str = "whisper-1") -> None:
        self.model_size = model_size
        self.api_key = api_key or os.environ.get("OPENAI_API_KEY", "")
        self.base_url = base_url.rstrip("/")
        self.model = model
        self._local = None
        self._local_failed = False

    @property
    def available(self) -> bool:
        return bool(self.api_key) or self._load_local() is not None

    def _load_local(self):
        if self._local is not None or self._local_failed:
            return self._local
        try:
            from faster_whisper import WhisperModel  # type: ignore

            self._local = WhisperModel(self.model_size, device="auto", compute_type="int8")
            log.info("faster-whisper loaded (%s)", self.model_size)
        except Exception as exc:
            self._local_failed = True
            log.info("faster-whisper unavailable: %s", exc)
        return self._local

    def transcribe(self, pcm: bytes, sample_rate: int = SAMPLE_RATE) -> str:
        if len(pcm) < sample_rate:  # shorter than 0.5 s of 16-bit mono
            return ""
        local = self._load_local()
        if local is not None:
            try:
                segments, _info = local.transcribe(io.BytesIO(pcm_to_wav(pcm, sample_rate)), language=None)
                return " ".join(seg.text.strip() for seg in segments).strip()
            except Exception as exc:
                log.warning("local transcription failed: %s", exc)
        if self.api_key:
            return self._remote(pcm, sample_rate)
        return ""

    def _remote(self, pcm: bytes, sample_rate: int) -> str:
        boundary = "----pcauto" + os.urandom(8).hex()
        wav = pcm_to_wav(pcm, sample_rate)
        parts: list[bytes] = []
        parts.append(f"--{boundary}\r\nContent-Disposition: form-data; name=\"model\"\r\n\r\n{self.model}\r\n".encode())
        parts.append(
            f"--{boundary}\r\nContent-Disposition: form-data; name=\"file\"; filename=\"audio.wav\"\r\n"
            f"Content-Type: audio/wav\r\n\r\n".encode() + wav + b"\r\n"
        )
        parts.append(f"--{boundary}--\r\n".encode())
        body = b"".join(parts)
        request = urllib.request.Request(f"{self.base_url}/audio/transcriptions", data=body, method="POST")
        request.add_header("Authorization", f"Bearer {self.api_key}")
        request.add_header("Content-Type", f"multipart/form-data; boundary={boundary}")
        try:
            with urllib.request.urlopen(request, timeout=60) as response:
                data = json.loads(response.read().decode("utf-8"))
            return str(data.get("text", "")).strip()
        except Exception as exc:
            log.warning("remote transcription failed: %s", exc)
            return ""


class StreamingTranscriber:
    """Energy-VAD streaming wrapper: emits one transcript per utterance."""

    def __init__(self, transcriber: Transcriber, on_text: Callable[[str], None],
                 threshold: float = 420.0, silence_ms: int = 700, max_utterance_s: float = 15.0,
                 sample_rate: int = SAMPLE_RATE) -> None:
        self.transcriber = transcriber
        self.on_text = on_text
        self.threshold = threshold
        self.silence_ms = silence_ms
        self.max_utterance_s = max_utterance_s
        self.sample_rate = sample_rate
        self._buf = bytearray()
        self._silence = 0.0
        self._speaking = False
        self._frames = deque(maxlen=8)

    def feed(self, pcm: bytes) -> str | None:
        """Push one chunk; returns text when an utterance completes."""
        if not pcm:
            return None
        chunk_ms = 1000.0 * (len(pcm) / 2) / self.sample_rate
        level = rms(pcm)
        if level > self.threshold:
            self._speaking = True
            self._silence = 0.0
            self._buf.extend(pcm)
        elif self._speaking:
            self._silence += chunk_ms
            self._buf.extend(pcm)
            if self._silence >= self.silence_ms:
                text = self._flush()
                return text
        if self._speaking and len(self._buf) / 2 / self.sample_rate >= self.max_utterance_s:
            return self._flush()
        return None

    def _flush(self) -> str:
        pcm = bytes(self._buf)
        self._buf.clear()
        self._speaking = False
        self._silence = 0.0
        text = self.transcriber.transcribe(pcm, self.sample_rate)
        if text:
            log.info("voice: %s", text)
            self.on_text(text)
        return text


class NullTranscriber:
    available = False

    def transcribe(self, pcm: bytes, sample_rate: int = SAMPLE_RATE) -> str:
        return ""
