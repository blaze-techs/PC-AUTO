"""Configuration and on-disk state for PC Auto.

Everything lives under ``~/.pcauto`` unless ``PCAUTO_HOME`` says otherwise:

    config.json     user settings
    tokens.json     paired devices
    logs/           rotating logs
    uploads/        prompts, scripts and videos sent from the phone
    screenshots/    snapshots taken by the agent
"""
from __future__ import annotations

import json
import os
import secrets
import socket
import uuid
from dataclasses import asdict, dataclass, field
from pathlib import Path


def home() -> Path:
    root = Path(os.environ.get("PCAUTO_HOME") or (Path.home() / ".pcauto"))
    root.mkdir(parents=True, exist_ok=True)
    return root


def _env_bool(name: str, default: bool) -> bool:
    raw = os.environ.get(name)
    if raw is None:
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


@dataclass
class Config:
    host: str = "0.0.0.0"
    port: int = 8765
    # streaming
    fps: float = 12.0
    quality: int = 70
    max_width: int = 1600
    model_image_width: int = 1280
    # agent
    guard_mode: str = "confirm"          # auto | confirm | strict | dry
    approval_timeout: float = 90.0
    max_steps: int = 30
    cursor_speed: float = 1.0
    respect_user_input: bool = True
    # llm / asr
    llm_model: str = ""
    llm_base_url: str = ""
    asr_model_size: str = "base"
    tts: bool = False
    # security
    pairing_code: str = ""
    tls_cert: str = ""
    tls_key: str = ""
    allow_lan: bool = True
    allow_shell: bool = False
    device_id: str = field(default_factory=lambda: uuid.uuid4().hex)
    device_name: str = field(default_factory=lambda: socket.gethostname())
    uploads_dir: str = ""
    extra: dict = field(default_factory=dict)

    # ------------------------------------------------------------------ paths
    @property
    def path(self) -> Path:
        return home() / "config.json"

    @property
    def tokens_path(self) -> Path:
        return home() / "tokens.json"

    @property
    def uploads(self) -> Path:
        root = Path(self.uploads_dir) if self.uploads_dir else home() / "uploads"
        root.mkdir(parents=True, exist_ok=True)
        return root

    # ------------------------------------------------------------------ io
    @classmethod
    def load(cls) -> "Config":
        config = cls()
        path = config.path
        if path.exists():
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
                for key, value in data.items():
                    if hasattr(config, key):
                        setattr(config, key, value)
                    else:
                        config.extra[key] = value
            except Exception:
                pass
        # environment overrides
        config.host = os.environ.get("PCAUTO_HOST", config.host)
        config.port = int(os.environ.get("PCAUTO_PORT", config.port))
        config.fps = float(os.environ.get("PCAUTO_FPS", config.fps))
        config.quality = int(os.environ.get("PCAUTO_QUALITY", config.quality))
        config.max_width = int(os.environ.get("PCAUTO_MAX_WIDTH", config.max_width))
        config.guard_mode = os.environ.get("PCAUTO_GUARD", config.guard_mode)
        config.llm_model = os.environ.get("PCAUTO_LLM_MODEL", config.llm_model)
        config.llm_base_url = os.environ.get("PCAUTO_LLM_BASE_URL", config.llm_base_url)
        config.pairing_code = os.environ.get("PCAUTO_PAIRING_CODE", config.pairing_code)
        config.tls_cert = os.environ.get("PCAUTO_TLS_CERT", config.tls_cert)
        config.tls_key = os.environ.get("PCAUTO_TLS_KEY", config.tls_key)
        config.respect_user_input = _env_bool("PCAUTO_RESPECT_USER", config.respect_user_input)
        config.tts = _env_bool("PCAUTO_TTS", config.tts)
        config.uploads_dir = os.environ.get("PCAUTO_UPLOADS", config.uploads_dir)
        return config

    def save(self) -> Path:
        path = self.path
        data = asdict(self)
        path.write_text(json.dumps(data, indent=2), encoding="utf-8")
        try:
            os.chmod(path, 0o600)
        except OSError:
            pass
        return path

    # --------------------------------------------------------------- pairing
    def new_pairing_code(self) -> str:
        if self.pairing_code:
            return self.pairing_code
        return f"{secrets.randbelow(900000) + 100000}"

    def load_tokens(self) -> dict:
        path = self.tokens_path
        if not path.exists():
            return {}
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except Exception:
            return {}

    def save_tokens(self, tokens: dict) -> None:
        path = self.tokens_path
        path.write_text(json.dumps(tokens, indent=2), encoding="utf-8")
        try:
            os.chmod(path, 0o600)
        except OSError:
            pass

    def lan_addresses(self) -> list[str]:
        addresses: list[str] = []
        try:
            for info in socket.getaddrinfo(socket.gethostname(), None):
                addr = info[4][0]
                if ":" in addr or addr.startswith("127."):
                    continue
                if addr not in addresses:
                    addresses.append(addr)
        except Exception:
            pass
        # UDP trick to discover the primary outbound interface
        try:
            probe = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            probe.connect(("8.8.8.8", 80))
            primary = probe.getsockname()[0]
            probe.close()
            if primary not in addresses:
                addresses.insert(0, primary)
        except Exception:
            pass
        return addresses or ["127.0.0.1"]

    def url(self, host: str | None = None) -> str:
        scheme = "https" if self.tls_cert and self.tls_key else "http"
        return f"{scheme}://{host or self.lan_addresses()[0]}:{self.port}"
