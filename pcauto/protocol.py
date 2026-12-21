"""PC Auto wire protocol.

Two transports carry this protocol:

* WebSocket text frames -> JSON messages built with :func:`msg`.
* WebSocket binary frames -> screen frames::

      FRAME <seq> <width> <height> <quality> <mode>\n<jpeg bytes>

  ``mode`` is ``key`` for a full keyframe and ``delta`` for a tile-updated
  frame.  Keeping the header as one ASCII line means any client can split on
  the first newline without a binary parser.
"""
from __future__ import annotations

import json
import time
import uuid
from typing import Any

PROTOCOL_VERSION = 1

# phone/remote -> PC
C_PROMPT = "prompt"            # {"text": str, "mode": "auto"|"script"|"video"}
C_VOICE_TEXT = "voice_text"    # {"text": str}  (on-device or server ASR result)
C_AUDIO = "audio"              # binary pcm16 @16k mono, 100 ms chunks
C_CONTROL = "control"          # {"action": "start"|"pause"|"stop"|"takeover"|"approve"|"deny"}
C_UPLOAD = "upload"            # {"upload_id": str, "kind": "script"|"video"|"text", "text": optional}
C_ANNOTATE = "annotate"        # {"shape": {...}} remote drawing on the PC screen
C_TAP = "tap"                  # {"x": int, "y": int} click at PC coordinates from the preview
C_CAMERA = "camera"            # {"data": b64 jpeg, "w": int, "h": int} phone as a webcam
C_POWER = "power"              # {"action": "sleep"|..., "confirm": bool, "delay": int}
C_PING = "ping"

# PC -> remote
E_STATE = "state"              # {"state": "idle"|"running"|"paused"|"waiting_approval"}
E_TASK = "task"                # {"task_id", "goal", "source", "steps": [...]}
E_STEP = "step"                # {"task_id", "index", "action": {...}, "result": str}
E_LOG = "log"                  # {"level", "text"}
E_APPROVAL = "approval_request"  # {"request_id", "action", "reason"}
E_FRAME_META = "frame_meta"    # {"w","h","scale","fps"}
E_PONG = "pong"
E_ERROR = "error"              # {"text": str}
E_PAIR_INFO = "pair_info"      # {"code", "host", "port", "device"}
E_UPDATE = "update"            # {"version", "url", "notes"} newer build available
E_CAMERA = "camera_status"     # {"has_frame", "fps", ...}

CONTROL_ACTIONS = {"start", "pause", "stop", "takeover", "approve", "deny"}


def msg(kind: str, **fields: Any) -> dict:
    out = {"t": kind, "v": PROTOCOL_VERSION, "id": uuid.uuid4().hex[:12], "ts": time.time()}
    out.update(fields)
    return out


def encode(obj: dict) -> str:
    return json.dumps(obj, separators=(",", ":"), default=str)


def decode(raw: str | bytes) -> dict:
    if isinstance(raw, bytes):
        raw = raw.decode("utf-8", "replace")
    data = json.loads(raw)
    if not isinstance(data, dict):
        raise ValueError("protocol message must be a JSON object")
    return data


def encode_frame(seq: int, width: int, height: int, quality: int, jpeg: bytes, mode: str = "key") -> bytes:
    header = f"FRAME {seq} {width} {height} {quality} {mode}\n".encode("ascii")
    return header + jpeg


def decode_frame_header(payload: bytes) -> tuple[dict, bytes]:
    nl = payload.find(b"\n", 0, 128)
    if nl < 0:
        raise ValueError("missing frame header")
    parts = payload[:nl].decode("ascii", "replace").split()
    if not parts or parts[0] != "FRAME":
        raise ValueError("not a frame payload")
    meta = {
        "seq": int(parts[1]),
        "w": int(parts[2]),
        "h": int(parts[3]),
        "quality": int(parts[4]),
        "mode": parts[5] if len(parts) > 5 else "key",
    }
    return meta, payload[nl + 1:]
