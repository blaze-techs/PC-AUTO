"""Video illustration -> task plan.

The user records themselves doing something ("here is how you rename a batch of
files") and PC Auto turns the clip into an executable script.

Pipeline:

1. sample frames with ``ffmpeg`` (scene-change aware),
2. OCR each frame for on-screen text cues (optional ``pytesseract``),
3. if an LLM is configured, ask a vision model for the step list,
4. otherwise fall back to motion analysis: a localised pixel change is treated
   as a click target, a full-frame change as navigation.

Both paths return a :class:`pcauto.core.script.Script`, so the same executor,
approval gate and audit log apply.
"""
from __future__ import annotations

import json
import logging
import os
import shutil
import subprocess
import tempfile
from dataclasses import dataclass, field
from pathlib import Path

from pcauto.core.actions import Action
from pcauto.core.script import Script

log = logging.getLogger(__name__)

PLANNER_PROMPT = """You are given frames sampled from a screen recording in order.
Reconstruct the exact steps the human performed so they can be replayed on a
different machine. Coordinates must be pixel coordinates of the frames.

Reply with JSON only:
{"goal": "...", "steps": [
  {"type":"open","target":"explorer"},
  {"type":"click","x":120,"y":300},
  {"type":"key","keys":"ctrl+a"},
  {"type":"type","text":"report"},
  {"type":"wait","seconds":1}
]}
Only include actions that are visible in the frames. Prefer keyboard shortcuts
over pixel clicks when the recording shows them."""


@dataclass
class Event:
    frame_index: int
    bbox: tuple[int, int, int, int] = (0, 0, 0, 0)
    kind: str = "click"
    text: str = ""

    @property
    def center(self) -> tuple[int, int]:
        x0, y0, x1, y1 = self.bbox
        return (x0 + x1) // 2, (y0 + y1) // 2


@dataclass
class VideoPlan:
    goal: str
    script: Script
    frames: list = field(default_factory=list)
    events: list[Event] = field(default_factory=list)
    engine: str = "heuristic"

    def summary(self) -> dict:
        return {
            "goal": self.goal,
            "engine": self.engine,
            "steps": [s.to_dict() for s in self.script.steps],
            "frames": len(self.frames),
            "events": [{"frame": e.frame_index, "kind": e.kind, "bbox": e.bbox, "text": e.text}
                       for e in self.events],
        }


def ffmpeg_available() -> bool:
    return shutil.which("ffmpeg") is not None


def probe(path: str) -> dict:
    if not shutil.which("ffprobe"):
        return {}
    try:
        out = subprocess.run(
            ["ffprobe", "-v", "quiet", "-print_format", "json", "-show_format", "-show_streams", path],
            capture_output=True, text=True, timeout=30,
        ).stdout
        return json.loads(out or "{}")
    except Exception:
        return {}


def extract_frames(path: str, fps: float = 1.0, max_frames: int = 24, width: int = 1280) -> list:
    """Sample frames as PIL images."""
    from PIL import Image

    path = str(path)
    if not ffmpeg_available():
        raise RuntimeError("ffmpeg is required to analyse video illustrations")
    tmp = tempfile.mkdtemp(prefix="pcauto-video-")
    pattern = os.path.join(tmp, "f%04d.jpg")
    cmd = ["ffmpeg", "-y", "-loglevel", "error", "-i", path,
           "-vf", f"fps={fps},scale={width}:-1", "-frames:v", str(max_frames), pattern]
    subprocess.run(cmd, check=True, capture_output=True, timeout=300)
    files = sorted(Path(tmp).glob("f*.jpg"))
    frames = [Image.open(f).convert("RGB") for f in files]
    for f in files:
        try:
            f.unlink()
        except OSError:
            pass
    os.rmdir(tmp)
    return frames


def ocr(image) -> str:
    try:
        import pytesseract  # type: ignore

        return " ".join(pytesseract.image_to_string(image).split())[:300]
    except Exception:
        return ""


def detect_events(frames: list, threshold: float = 12.0, min_area: int = 240) -> list[Event]:
    """Localise frame-to-frame changes to guess where the human clicked."""
    try:
        import numpy as np
    except Exception:  # pragma: no cover
        return []

    events: list[Event] = []
    for index in range(1, len(frames)):
        a = np.asarray(frames[index - 1].convert("L").resize((320, 180)), dtype=np.int16)
        b = np.asarray(frames[index].convert("L").resize((320, 180)), dtype=np.int16)
        diff = np.abs(b - a)
        mask = diff > threshold
        area = int(mask.sum())
        if area < min_area // 20:
            continue
        ys, xs = np.nonzero(mask)
        if len(xs) == 0:
            continue
        scale_x = frames[index].width / 320
        scale_y = frames[index].height / 180
        bbox = (int(xs.min() * scale_x), int(ys.min() * scale_y),
                int(xs.max() * scale_x), int(ys.max() * scale_y))
        full = (bbox[2] - bbox[0]) > frames[index].width * 0.55
        kind = "navigate" if full else "click"
        text = ocr(frames[index]) if kind == "click" else ""
        events.append(Event(index, bbox, kind, text))
    return events


def plan_from_frames(frames: list, goal: str = "", llm=None) -> VideoPlan:
    if not frames:
        raise RuntimeError("no frames extracted from video")

    if llm is not None and getattr(llm, "enabled", False):
        try:
            content: list[dict] = [{"type": "text", "text": PLANNER_PROMPT + f"\n\nGOAL: {goal or 'replay the recording'}"}]
            step = max(1, len(frames) // 8)
            for image in frames[::step][:8]:
                from pcauto.core.llm import image_to_data_url

                content.append({"type": "image_url", "image_url": {"url": image_to_data_url(image, 1024)}})
            raw = llm.chat([{"role": "user", "content": content}])
            match = raw[raw.find("{"): raw.rfind("}") + 1]
            data = json.loads(match)
            steps = [Action.from_dict(item) for item in data.get("steps", [])]
            script = Script(name=goal or "video-plan", steps=steps,
                            description=data.get("goal", goal))
            return VideoPlan(goal=data.get("goal", goal), script=script, frames=frames, engine="llm")
        except Exception as exc:
            log.warning("LLM video planning failed (%s), using motion analysis", exc)

    events = detect_events(frames)
    steps: list[Action] = []
    for event in events:
        if event.kind == "click":
            x, y = event.center
            steps.append(Action.make("click", x=x, y=y))
            steps.append(Action.make("wait", seconds=0.6))
        else:
            steps.append(Action.make("wait", seconds=0.4))
    if not steps:
        steps = [Action.make("annotate", shape={"kind": "text", "x": 40, "y": 60,
                                               "label": "no clear steps found in the video"}),
                 Action.make("finish", summary="video contained no detectable steps")]
    script = Script(name=goal or "video-plan", steps=steps, description="auto-generated from video")
    return VideoPlan(goal=goal, script=script, frames=frames, events=events, engine="heuristic")


def video_to_plan(path: str, goal: str = "", llm=None, fps: float = 1.0, max_frames: int = 24) -> VideoPlan:
    frames = extract_frames(path, fps=fps, max_frames=max_frames)
    return plan_from_frames(frames, goal=goal, llm=llm)
