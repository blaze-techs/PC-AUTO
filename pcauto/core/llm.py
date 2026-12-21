"""LLM access: OpenAI-compatible vision calls plus an offline fallback planner.

Only the standard library is used for HTTP so the frozen ``.exe`` stays small
and works with any OpenAI-compatible endpoint (OpenAI, Azure, OpenRouter,
Ollama, LM Studio, vLLM...).
"""
from __future__ import annotations

import base64
import io
import json
import logging
import os
import re
import time
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from typing import Any

from pcauto.core.actions import Action, parse_actions

log = logging.getLogger(__name__)

SYSTEM_PROMPT = """You are PC Auto, an agent that operates a Windows desktop for the user.
You receive a live screenshot and the conversation so far, and you reply with the
next few actions. Work fast: prefer one or two decisive actions per turn.

Reply with a single JSON object, no markdown fence:

{"thought": "<one short sentence>", "actions": [<action>, ...], "done": false}

Action objects (coordinates are pixels in the screenshot you were given):
  {"type":"move","x":120,"y":300}
  {"type":"click","x":120,"y":300,"button":"left","clicks":1}
  {"type":"drag","x":10,"y":10,"to_x":200,"to_y":200}
  {"type":"scroll","dx":0,"dy":-3}
  {"type":"type","text":"hello world"}
  {"type":"key","keys":"ctrl+s"}
  {"type":"wait","seconds":1.5}
  {"type":"open","target":"notepad"}
  {"type":"shell","command":"dir"}
  {"type":"annotate","shape":{"kind":"circle","x":100,"y":200,"r":40,"label":"click here"}}
  {"type":"speak","text":"I opened the file"}
  {"type":"finish","summary":"what you achieved"}

Rules:
- Never invent UI that is not visible in the screenshot.
- Use keyboard shortcuts when they are faster and reliable.
- For destructive, financial or messaging actions, first explain and then emit the
  action; the runtime pauses for human approval on its own.
- If the user's request is ambiguous, use {"type":"ask","text":"..."} once.
- Emit {"type":"finish", ...} when the goal is reached or impossible.
"""


@dataclass
class LLMConfig:
    api_key: str = ""
    base_url: str = "https://api.openai.com/v1"
    model: str = "gpt-4o-mini"
    timeout: float = 60.0
    max_tokens: int = 900
    temperature: float = 0.1
    extra_headers: dict[str, str] = field(default_factory=dict)

    @classmethod
    def from_env(cls) -> "LLMConfig":
        key = (os.environ.get("PCAUTO_LLM_API_KEY") or os.environ.get("OPENAI_API_KEY")
               or os.environ.get("PCAUTO_API_KEY") or "")
        base = (os.environ.get("PCAUTO_LLM_BASE_URL") or os.environ.get("OPENAI_BASE_URL")
                or "https://api.openai.com/v1")
        model = os.environ.get("PCAUTO_LLM_MODEL") or os.environ.get("OPENAI_MODEL") or "gpt-4o-mini"
        return cls(api_key=key, base_url=base.rstrip("/"), model=model)

    @property
    def enabled(self) -> bool:
        return bool(self.api_key)


def _post_json(url: str, payload: dict, headers: dict[str, str], timeout: float) -> dict:
    body = json.dumps(payload).encode("utf-8")
    request = urllib.request.Request(url, data=body, method="POST")
    request.add_header("Content-Type", "application/json")
    for key, value in headers.items():
        request.add_header(key, value)
    with urllib.request.urlopen(request, timeout=timeout) as response:
        return json.loads(response.read().decode("utf-8"))


def image_to_data_url(image, max_width: int = 1280, quality: int = 80) -> str:
    from pcauto.core.capture import encode_jpeg

    jpeg, _, _ = encode_jpeg(image, quality, max_width)
    return "data:image/jpeg;base64," + base64.b64encode(jpeg).decode("ascii")


class LLMClient:
    """Thin wrapper over ``/chat/completions``."""

    def __init__(self, config: LLMConfig | None = None) -> None:
        self.config = config or LLMConfig.from_env()
        self.last_error = ""
        self.calls = 0

    @property
    def enabled(self) -> bool:
        return self.config.enabled

    def chat(self, messages: list[dict], timeout: float | None = None) -> str:
        if not self.enabled:
            raise RuntimeError("no LLM API key configured")
        payload = {
            "model": self.config.model,
            "messages": messages,
            "temperature": self.config.temperature,
            "max_tokens": self.config.max_tokens,
            "response_format": {"type": "json_object"},
        }
        headers = {"Authorization": f"Bearer {self.config.api_key}", **self.config.extra_headers}
        url = f"{self.config.base_url}/chat/completions"
        last_exc: Exception | None = None
        for attempt in range(3):
            try:
                data = _post_json(url, payload, headers, timeout or self.config.timeout)
                self.calls += 1
                return data["choices"][0]["message"]["content"] or ""
            except urllib.error.HTTPError as exc:
                detail = exc.read().decode("utf-8", "replace")[:400]
                self.last_error = f"HTTP {exc.code}: {detail}"
                log.warning("LLM HTTP error %s: %s", exc.code, detail)
                if exc.code in {400, 401, 403, 404}:
                    raise RuntimeError(self.last_error) from exc
                last_exc = exc
            except Exception as exc:  # network hiccup
                self.last_error = str(exc)
                last_exc = exc
                log.warning("LLM call failed (%s), retrying", exc)
            time.sleep(1.2 * (attempt + 1))
        raise RuntimeError(f"LLM request failed: {last_exc}")

    def decide(self, image, goal: str, history: list[dict], transcript: list[str],
               screen_size: tuple[int, int]) -> dict:
        """Ask the model for the next actions."""
        messages: list[dict] = [{"role": "system", "content": SYSTEM_PROMPT}]
        context_lines = [f"GOAL: {goal}", f"SCREENSHOT SIZE: {screen_size[0]}x{screen_size[1]} pixels"]
        if transcript:
            context_lines.append("RECENT USER VOICE/TEXT: " + " | ".join(transcript[-6:]))
        messages.append({"role": "user", "content": "\n".join(context_lines)})

        for entry in history[-8:]:
            messages.append({"role": "assistant", "content": json.dumps(entry)})

        messages.append({
            "role": "user",
            "content": [
                {"type": "text", "text": "Current screen. What are the next actions?"},
                {"type": "image_url", "image_url": {"url": image_to_data_url(image), "detail": "high"}},
            ],
        })
        raw = self.chat(messages)
        try:
            data = json.loads(raw)
        except json.JSONDecodeError:
            match = re.search(r"\{.*\}", raw, re.S)
            if not match:
                raise RuntimeError(f"model did not return JSON: {raw[:200]}")
            data = json.loads(match.group(0))
        if not isinstance(data, dict):
            data = {"actions": data}
        data.setdefault("actions", [])
        return data


class HeuristicPlanner:
    """Offline planner: understands simple, explicit commands.

    Used when no API key is present so that voice/prompt/script control still
    works out of the box.  It is deliberately literal - no guessing.
    """

    OPEN_HINTS = {
        "notepad": "notepad", "calculator": "calc", "calc": "calc", "paint": "mspaint",
        "explorer": "explorer", "files": "explorer", "cmd": "cmd", "terminal": "wt",
        "powershell": "powershell", "settings": "ms-settings:", "browser": "msedge",
        "chrome": "chrome", "edge": "msedge", "word": "winword", "excel": "excel",
        "spotify": "spotify", "vscode": "code", "code": "code",
    }

    def plan(self, goal: str) -> list[Action]:
        text = goal.strip()
        lowered = text.lower()
        actions: list[Action] = []

        # "open notepad and type hello" / "click 10 20; wait 1"
        verbs = r"(?:open|launch|start|run|type|write|enter|press|key|hit|click|tap|wait|sleep|delay|scroll|finish)"
        for chunk in re.split(rf"\s+then\s+|\s*;\s*|\s+and\s+(?={verbs}\b)|\s*,\s*(?={verbs}\b)", lowered):
            chunk = chunk.strip()
            if not chunk:
                continue
            actions.extend(self._chunk(chunk, original=text))
        if not actions:
            actions.append(Action.make("ask", text=(
                "I can run explicit commands such as 'open notepad', 'type hello', "
                "'press ctrl+s', 'click 100 200', 'wait 2', or a script file. "
                "Set PCAUTO_LLM_API_KEY for free-form requests.")))
        return actions

    def _chunk(self, chunk: str, original: str) -> list[Action]:
        m = re.match(r"^(?:please\s+)?(?:open|launch|start|run)\s+(.+)$", chunk)
        if m:
            target = m.group(1).strip()
            target = self.OPEN_HINTS.get(target, target)
            return [Action.make("open", target=target)]
        m = re.match(r"^(?:type|write|enter)\s+(.+)$", chunk)
        if m:
            value = m.group(1)
            # recover original casing from the untouched prompt
            idx = original.lower().find(value)
            if idx >= 0:
                value = original[idx: idx + len(value)]
            return [Action.make("type", text=value.strip().strip('"\''))]
        m = re.match(r"^(?:press|key|hit)\s+(.+)$", chunk)
        if m:
            return [Action.make("key", keys=m.group(1).strip())]
        m = re.match(r"^(?:click|tap)\s+(-?\d+)\s+(-?\d+)$", chunk)
        if m:
            return [Action.make("click", x=int(m.group(1)), y=int(m.group(2)))]
        m = re.match(r"^(?:wait|sleep|delay)\s+([\d.]+)$", chunk)
        if m:
            return [Action.make("wait", seconds=float(m.group(1)))]
        m = re.match(r"^(?:scroll)\s+(-?\d+)$", chunk)
        if m:
            return [Action.make("scroll", dy=int(m.group(1)))]
        if chunk.startswith("finish") or chunk in {"done", "stop"}:
            return [Action.make("finish", summary=chunk)]
        if chunk.startswith("shell ") or chunk.startswith("cmd "):
            return [Action.make("shell", command=chunk.split(" ", 1)[1])]
        return []


def parse_model_actions(data: dict) -> tuple[list[Action], str, bool]:
    """Extract (actions, thought, done) from a model reply."""
    thought = str(data.get("thought", ""))
    done = bool(data.get("done", False))
    raw_actions: Any = data.get("actions", [])
    actions: list[Action] = []
    for item in raw_actions if isinstance(raw_actions, list) else [raw_actions]:
        try:
            actions.extend(parse_actions(item))
        except Exception as exc:
            log.warning("dropping invalid action %s: %s", item, exc)
    if any(a.type == "finish" for a in actions):
        done = True
    return actions, thought, done


def describe_screen_prompt(goal: str) -> str:
    return f"Goal: {goal}"


def summarize_image(image, max_width: int = 1280) -> str:
    """Return a data URL; kept for callers that need base64 only."""
    return image_to_data_url(image, max_width)
