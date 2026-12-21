"""The AI that drives PC Auto: provider settings, chat and tool calling.

The desktop app, the browser console and the phone all talk to this module.  It
stores one provider configuration in ``<home>/ai.json`` (mode 0600) and speaks
four dialects:

* ``openai``    - OpenAI, OpenRouter, Groq, LM Studio, vLLM, Ollama (``/v1``)
* ``anthropic`` - Claude
* ``gemini``    - Google Generative Language API
* ``offline``   - no key: the deterministic planner in :mod:`pcauto.core.llm`

Keys can also come from the environment (``PCAUTO_AI_API_KEY``,
``OPENAI_API_KEY``, ``ANTHROPIC_API_KEY``, ``GEMINI_API_KEY``), which is what
the frozen ``.exe`` uses when nobody typed a key into the app.
"""
from __future__ import annotations

import json
import logging
import os
import time
import urllib.error
import urllib.request
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Callable

log = logging.getLogger(__name__)

CHAT_SYSTEM = """You are PC Auto, the assistant built into a remote-control app for
this Windows PC. The user talks to you from the desktop app or from their phone.

You can hold a normal conversation, and you can act on the PC by calling the
tools you are given (open apps, type text, press keys, click, run a script,
power the machine, capture the screen, hand a goal to the computer-use agent).

Rules:
- Answer in the user's language, plainly and briefly. No markdown fences.
- Only call a tool when the user actually asked for something to happen on the PC.
- Before anything destructive (shutdown, restart, deleting, sending money,
  messaging someone) say what you are about to do and ask for a clear yes.
- After acting, report what happened in one short sentence.
- If a tool fails, say what failed instead of inventing success.
"""

PROVIDERS: dict[str, dict[str, Any]] = {
    "openai": {
        "label": "OpenAI",
        "style": "openai",
        "base_url": "https://api.openai.com/v1",
        "model": "gpt-4o-mini",
        "key_env": ("PCAUTO_AI_API_KEY", "OPENAI_API_KEY"),
        "needs_key": True,
        "docs": "platform.openai.com/api-keys",
    },
    "openrouter": {
        "label": "OpenRouter",
        "style": "openai",
        "base_url": "https://openrouter.ai/api/v1",
        "model": "openai/gpt-4o-mini",
        "key_env": ("PCAUTO_AI_API_KEY", "OPENROUTER_API_KEY"),
        "needs_key": True,
        "docs": "openrouter.ai/keys",
    },
    "groq": {
        "label": "Groq",
        "style": "openai",
        "base_url": "https://api.groq.com/openai/v1",
        "model": "llama-3.3-70b-versatile",
        "key_env": ("PCAUTO_AI_API_KEY", "GROQ_API_KEY"),
        "needs_key": True,
        "docs": "console.groq.com/keys",
    },
    "ollama": {
        "label": "Ollama (local)",
        "style": "openai",
        "base_url": "http://127.0.0.1:11434/v1",
        "model": "llama3.2",
        "key_env": (),
        "needs_key": False,
        "docs": "ollama.com",
    },
    "lmstudio": {
        "label": "LM Studio (local)",
        "style": "openai",
        "base_url": "http://127.0.0.1:1234/v1",
        "model": "local-model",
        "key_env": (),
        "needs_key": False,
        "docs": "lmstudio.ai",
    },
    "anthropic": {
        "label": "Anthropic Claude",
        "style": "anthropic",
        "base_url": "https://api.anthropic.com/v1",
        "model": "claude-3-5-sonnet-latest",
        "key_env": ("PCAUTO_AI_API_KEY", "ANTHROPIC_API_KEY"),
        "needs_key": True,
        "docs": "console.anthropic.com/settings/keys",
    },
    "gemini": {
        "label": "Google Gemini",
        "style": "gemini",
        "base_url": "https://generativelanguage.googleapis.com/v1beta",
        "model": "gemini-1.5-flash",
        "key_env": ("PCAUTO_AI_API_KEY", "GEMINI_API_KEY", "GOOGLE_API_KEY"),
        "needs_key": True,
        "docs": "aistudio.google.com/apikey",
    },
    "custom": {
        "label": "Custom OpenAI-compatible",
        "style": "openai",
        "base_url": "",
        "model": "",
        "key_env": ("PCAUTO_AI_API_KEY",),
        "needs_key": False,
        "docs": "any /v1/chat/completions endpoint",
    },
}


class AIError(Exception):
    """Raised for configuration or provider problems the user can fix."""


@dataclass
class AIConfig:
    provider: str = "openai"
    base_url: str = ""
    model: str = ""
    api_key: str = ""
    temperature: float = 0.3
    max_tokens: int = 700
    allow_control: bool = True
    system_prompt: str = CHAT_SYSTEM
    updated: float = 0.0

    # ------------------------------------------------------------------ load
    @staticmethod
    def path(home: Path | None = None) -> Path:
        root = home or _home()
        return Path(root) / "ai.json"

    @classmethod
    def load(cls, home: Path | None = None) -> "AIConfig":
        path = cls.path(home)
        data: dict[str, Any] = {}
        try:
            if path.exists():
                data = json.loads(path.read_text(encoding="utf-8"))
        except Exception as exc:
            log.warning("cannot read %s: %s", path, exc)
        config = cls(**{k: v for k, v in data.items() if k in cls.__annotations__})
        config.apply_env()
        return config

    def save(self, home: Path | None = None) -> Path:
        path = self.path(home)
        path.parent.mkdir(parents=True, exist_ok=True)
        self.updated = time.time()
        path.write_text(json.dumps(asdict(self), indent=2), encoding="utf-8")
        try:
            path.chmod(0o600)
        except OSError:
            pass
        return path

    # ------------------------------------------------------------- behaviour
    def preset(self) -> dict[str, Any]:
        return PROVIDERS.get(self.provider, PROVIDERS["custom"])

    def apply_env(self) -> None:
        preset = self.preset()
        if not self.api_key:
            for name in preset.get("key_env", ()):
                value = os.environ.get(name)
                if value:
                    self.api_key = value
                    break
        if not self.base_url:
            self.base_url = str(preset.get("base_url") or "")
        if not self.model:
            self.model = str(preset.get("model") or "")

    def set_provider(self, name: str) -> None:
        name = (name or "").strip().lower()
        if name not in PROVIDERS:
            raise AIError(f"unknown provider {name!r}; try one of {', '.join(PROVIDERS)}")
        self.provider = name
        preset = PROVIDERS[name]
        # `custom` and `ollama` have no default endpoint: keep whatever the user
        # already configured instead of silently wiping it.
        if preset.get("base_url"):
            self.base_url = str(preset["base_url"])
        if preset.get("model"):
            self.model = str(preset["model"])
        self.apply_env()

    @property
    def style(self) -> str:
        return str(self.preset().get("style", "openai"))

    @property
    def needs_key(self) -> bool:
        return bool(self.preset().get("needs_key", True))

    @property
    def enabled(self) -> bool:
        return bool(self.base_url) and (bool(self.api_key) or not self.needs_key)

    def masked_key(self) -> str:
        key = self.api_key or ""
        if not key:
            return ""
        return f"{key[:3]}…{key[-4:]}" if len(key) > 12 else "set"

    def public(self) -> dict[str, Any]:
        """Everything except the key itself, for the API and the phone."""
        return {
            "provider": self.provider,
            "label": self.preset().get("label", self.provider),
            "style": self.style,
            "base_url": self.base_url,
            "model": self.model,
            "has_key": bool(self.api_key),
            "key_hint": self.masked_key(),
            "needs_key": self.needs_key,
            "enabled": self.enabled,
            "allow_control": self.allow_control,
            "temperature": self.temperature,
            "max_tokens": self.max_tokens,
            "docs": self.preset().get("docs", ""),
        }

    def update(self, payload: dict[str, Any]) -> "AIConfig":
        if "provider" in payload and payload["provider"]:
            self.set_provider(str(payload["provider"]))
        for name in ("base_url", "model", "api_key", "system_prompt"):
            value = payload.get(name)
            if isinstance(value, str) and value.strip():
                setattr(self, name, value.strip())
        if payload.get("api_key") in {"", "-"}:
            self.api_key = ""
        if "temperature" in payload and payload["temperature"] is not None:
            try:
                self.temperature = max(0.0, min(2.0, float(payload["temperature"])))
            except (TypeError, ValueError):
                pass
        if "max_tokens" in payload and payload["max_tokens"] is not None:
            try:
                self.max_tokens = max(64, min(8000, int(payload["max_tokens"])))
            except (TypeError, ValueError):
                pass
        if "allow_control" in payload:
            self.allow_control = bool(payload["allow_control"])
        self.apply_env()
        return self


def _home() -> Path:
    from pcauto.config import home

    return home()


# --------------------------------------------------------------------- HTTP
def _post(url: str, payload: dict, headers: dict[str, str], timeout: float) -> dict:
    body = json.dumps(payload).encode("utf-8")
    request = urllib.request.Request(url, data=body, method="POST")
    request.add_header("Content-Type", "application/json")
    for name, value in headers.items():
        request.add_header(name, value)
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return json.loads(response.read().decode("utf-8") or "{}")
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", errors="replace")[:400]
        raise AIError(f"{exc.code} from {url.split('?')[0]}: {detail}") from exc
    except urllib.error.URLError as exc:
        raise AIError(f"cannot reach {url.split('?')[0]}: {exc.reason}") from exc
    except TimeoutError as exc:
        raise AIError(f"timeout talking to {url.split('?')[0]}") from exc


def _headers(config: AIConfig) -> dict[str, str]:
    style = config.style
    if style == "anthropic":
        return {"x-api-key": config.api_key, "anthropic-version": "2023-06-01"}
    if style == "gemini":
        return {"x-goog-api-key": config.api_key}
    headers = {"Authorization": f"Bearer {config.api_key}"} if config.api_key else {}
    if config.provider == "openrouter":
        headers["HTTP-Referer"] = "https://github.com/blaze-techs/PC-AUTO"
        headers["X-Title"] = "PC Auto"
    return headers


# --------------------------------------------------------------------- chat
@dataclass
class Reply:
    text: str
    tool_calls: list[dict] = field(default_factory=list)
    raw: dict = field(default_factory=dict)
    model: str = ""

    def to_dict(self) -> dict:
        return {"text": self.text, "tool_calls": self.tool_calls, "model": self.model}


def complete(config: AIConfig, messages: list[dict], tools: list[dict] | None = None,
             timeout: float = 90.0) -> Reply:
    """One round trip to the provider, with optional tool definitions."""
    if not config.enabled:
        raise AIError(_missing_key_message(config))
    style = config.style
    base = config.base_url.rstrip("/")
    if style == "anthropic":
        return _complete_anthropic(config, base, messages, tools, timeout)
    if style == "gemini":
        return _complete_gemini(config, base, messages, tools, timeout)
    return _complete_openai(config, base, messages, tools, timeout)


def _missing_key_message(config: AIConfig) -> str:
    preset = config.preset()
    if config.needs_key and not config.api_key:
        return (f"{preset.get('label', config.provider)} needs an API key. "
                f"Get one at {preset.get('docs')} and add it with: ai key <provider> <key>")
    return "no AI provider configured; run: ai provider openai && ai key openai <key>"


def _complete_openai(config: AIConfig, base: str, messages: list[dict], tools: list[dict] | None,
                     timeout: float) -> Reply:
    payload: dict[str, Any] = {
        "model": config.model,
        "messages": messages,
        "temperature": config.temperature,
        "max_tokens": config.max_tokens,
    }
    if tools:
        payload["tools"] = tools
        payload["tool_choice"] = "auto"
    data = _post(f"{base}/chat/completions", payload, _headers(config), timeout)
    choices = data.get("choices") or [{}]
    message = (choices[0] or {}).get("message") or {}
    calls = []
    for call in message.get("tool_calls") or []:
        function = call.get("function") or {}
        calls.append({"id": call.get("id", ""), "name": function.get("name", ""),
                      "arguments": function.get("arguments") or "{}"})
    return Reply(text=(message.get("content") or "").strip(), tool_calls=calls, raw=data,
                 model=data.get("model", config.model))


def _complete_anthropic(config: AIConfig, base: str, messages: list[dict], tools: list[dict] | None,
                        timeout: float) -> Reply:
    system = "\n\n".join(m["content"] for m in messages if m.get("role") == "system")
    converted = []
    for message in messages:
        role = message.get("role")
        if role == "system":
            continue
        if role == "tool":
            converted.append({"role": "user", "content": [
                {"type": "tool_result", "tool_use_id": message.get("tool_call_id", ""),
                 "content": message.get("content", "")}]})
            continue
        converted.append({"role": "assistant" if role == "assistant" else "user",
                          "content": message.get("content") or ""})
    payload: dict[str, Any] = {"model": config.model, "max_tokens": config.max_tokens,
                               "temperature": config.temperature, "messages": converted}
    if system:
        payload["system"] = system
    if tools:
        payload["tools"] = [{"name": t["function"]["name"],
                             "description": t["function"].get("description", ""),
                             "input_schema": t["function"].get("parameters", {"type": "object"})}
                            for t in tools]
    data = _post(f"{base}/messages", payload, _headers(config), timeout)
    texts, calls = [], []
    for block in data.get("content") or []:
        if block.get("type") == "text":
            texts.append(block.get("text", ""))
        elif block.get("type") == "tool_use":
            calls.append({"id": block.get("id", ""), "name": block.get("name", ""),
                          "arguments": json.dumps(block.get("input") or {})})
    return Reply(text="\n".join(texts).strip(), tool_calls=calls, raw=data,
                 model=data.get("model", config.model))


def _complete_gemini(config: AIConfig, base: str, messages: list[dict], tools: list[dict] | None,
                     timeout: float) -> Reply:
    system = "\n\n".join(m["content"] for m in messages if m.get("role") == "system")
    contents = []
    for message in messages:
        role = message.get("role")
        if role == "system":
            continue
        contents.append({"role": "model" if role == "assistant" else "user",
                         "parts": [{"text": str(message.get("content") or "")}]})
    payload: dict[str, Any] = {"contents": contents,
                               "generationConfig": {"temperature": config.temperature,
                                                    "maxOutputTokens": config.max_tokens}}
    if system:
        payload["systemInstruction"] = {"parts": [{"text": system}]}
    if tools:
        payload["tools"] = [{"functionDeclarations": [
            {"name": t["function"]["name"], "description": t["function"].get("description", ""),
             "parameters": t["function"].get("parameters", {"type": "object"})} for t in tools]}]
    url = f"{base}/models/{config.model}:generateContent"
    data = _post(url, payload, _headers(config), timeout)
    candidates = data.get("candidates") or [{}]
    parts = ((candidates[0] or {}).get("content") or {}).get("parts") or []
    texts, calls = [], []
    for part in parts:
        if "text" in part:
            texts.append(part["text"])
        if "functionCall" in part:
            call = part["functionCall"]
            calls.append({"id": f"call_{len(calls)}", "name": call.get("name", ""),
                          "arguments": json.dumps(call.get("args") or {})})
    return Reply(text="\n".join(texts).strip(), tool_calls=calls, raw=data, model=config.model)


# ------------------------------------------------------------------- session
class AISession:
    """A chat conversation with the AI, including the tool loop.

    ``plugins`` is any object with ``schema()`` and ``run(name, args)`` - see
    :mod:`pcauto.core.plugins`.  Every executed tool call is appended to
    ``actions`` so the caller can log or replay what the AI did.
    """

    def __init__(self, config: AIConfig, plugins=None, max_rounds: int = 5) -> None:
        self.config = config
        self.plugins = plugins
        self.max_rounds = max_rounds
        self.history: list[dict] = []
        self.actions: list[dict] = []

    def reset(self) -> None:
        self.history.clear()
        self.actions.clear()

    def ask(self, text: str, allow_control: bool | None = None,
            on_action: Callable[[dict], None] | None = None) -> dict:
        text = (text or "").strip()
        if not text:
            raise AIError("empty message")
        control = self.config.allow_control if allow_control is None else bool(allow_control)
        tools = self.plugins.schema() if (self.plugins is not None and control) else None

        messages = [{"role": "system", "content": self.config.system_prompt}]
        messages += self.history[-20:]
        messages.append({"role": "user", "content": text})

        self.actions = []
        reply = Reply(text="")
        for _round in range(self.max_rounds):
            reply = complete(self.config, messages, tools=tools)
            if not reply.tool_calls:
                break
            messages.append({"role": "assistant", "content": reply.text or None,
                             "tool_calls": [{"id": c["id"], "type": "function",
                                             "function": {"name": c["name"],
                                                          "arguments": c["arguments"]}}
                                            for c in reply.tool_calls]})
            for call in reply.tool_calls:
                result = self._run_tool(call)
                self.actions.append({"tool": call["name"], "result": result})
                if on_action is not None:
                    try:
                        on_action(self.actions[-1])
                    except Exception:
                        pass
                messages.append({"role": "tool", "tool_call_id": call["id"],
                                 "name": call["name"], "content": json.dumps(result)[:4000]})
        else:
            reply = Reply(text=reply.text or "I stopped after several tool calls; ask me to continue.",
                          model=reply.model)

        answer = reply.text or self._summarise_actions()
        self.history.append({"role": "user", "content": text})
        self.history.append({"role": "assistant", "content": answer})
        self.history = self.history[-40:]
        return {"reply": answer, "actions": self.actions, "model": reply.model,
                "provider": self.config.provider, "control": control}

    def _run_tool(self, call: dict) -> Any:
        if self.plugins is None:
            return {"ok": False, "error": "no plugins registered"}
        try:
            args = json.loads(call.get("arguments") or "{}")
            if not isinstance(args, dict):
                args = {"value": args}
        except json.JSONDecodeError:
            return {"ok": False, "error": "arguments were not valid JSON"}
        try:
            return self.plugins.run(call.get("name", ""), args)
        except Exception as exc:
            return {"ok": False, "error": str(exc)}

    def _summarise_actions(self) -> str:
        if not self.actions:
            return "(the model returned an empty reply)"
        lines = []
        for action in self.actions:
            result = action.get("result") or {}
            ok = "ok" if (isinstance(result, dict) and result.get("ok", True)) else "failed"
            lines.append(f"{action['tool']}: {ok}")
        return "Done: " + ", ".join(lines)


def test_provider(config: AIConfig) -> dict:
    """Cheap round trip so the user can verify a key before trusting it."""
    started = time.time()
    reply = complete(config, [{"role": "system", "content": "Reply with the single word: ready"},
                              {"role": "user", "content": "ping"}], timeout=30.0)
    return {"ok": bool(reply.text), "reply": reply.text[:120], "model": reply.model,
            "ms": int((time.time() - started) * 1000), "provider": config.provider}
