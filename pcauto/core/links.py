"""AI link codes: how a phone or a browser gets permission to use the AI.

Three ways to link, all backed by the same record:

* a 6-character **code** typed into the app,
* a **QR code** that opens ``pcauto://ai?...`` on the phone,
* a **password-protected web link** (``/ai/link?code=...``) that asks for the
  password before it hands out the token.

Each link carries a scope (``chat`` or ``control``), an optional expiry and an
optional password hash.  Links are stored in ``<home>/links.json``; only hashes
of passwords are kept.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import logging
import secrets
import time
from pathlib import Path
from typing import Any

log = logging.getLogger(__name__)

ALPHABET = "23456789abcdefghjkmnpqrstuvwxyz"
SCOPES = {"chat", "control"}


class LinkError(Exception):
    pass


def _hash(password: str, salt: str) -> str:
    return hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt.encode("utf-8"), 120_000).hex()


class LinkStore:
    def __init__(self, home: Path | None = None) -> None:
        self.home = Path(home) if home else self._default_home()
        self.path = self.home / "links.json"
        self.links: dict[str, dict] = {}
        self.load()

    @staticmethod
    def _default_home() -> Path:
        from pcauto.config import home

        return home()

    def load(self) -> None:
        try:
            if self.path.exists():
                data = json.loads(self.path.read_text(encoding="utf-8"))
                if isinstance(data, dict):
                    self.links = data
        except Exception as exc:
            log.warning("cannot read %s: %s", self.path, exc)

    def save(self) -> None:
        self.home.mkdir(parents=True, exist_ok=True)
        self.path.write_text(json.dumps(self.links, indent=2), encoding="utf-8")
        try:
            self.path.chmod(0o600)
        except OSError:
            pass

    # ------------------------------------------------------------------ create
    def create(self, name: str = "phone", scope: str = "control", password: str = "",
               ttl_seconds: int = 0, url: str = "") -> dict:
        scope = scope if scope in SCOPES else "control"
        code = self._new_code()
        token = secrets.token_urlsafe(32)
        salt = secrets.token_hex(8)
        record = {
            "code": code,
            "token": token,
            "name": (name or "phone")[:40],
            "scope": scope,
            "created": time.time(),
            "expires": (time.time() + ttl_seconds) if ttl_seconds else 0,
            "salt": salt,
            "password_hash": _hash(password, salt) if password else "",
            "url": url,
            "used": 0,
        }
        self.links[code] = record
        self.save()
        return self.public(record)

    def _new_code(self) -> str:
        for _ in range(50):
            code = "".join(secrets.choice(ALPHABET) for _ in range(6))
            if code not in self.links:
                return code
        raise LinkError("cannot allocate a link code")

    # -------------------------------------------------------------------- view
    def public(self, record: dict) -> dict:
        """What the caller may see: never the token unless redeemed."""
        return {
            "code": record["code"],
            "name": record.get("name", ""),
            "scope": record.get("scope", "control"),
            "created": record.get("created", 0),
            "expires": record.get("expires", 0),
            "password": bool(record.get("password_hash")),
            "used": record.get("used", 0),
            "url": record.get("url", ""),
        }

    def get(self, code: str) -> dict:
        record = self.links.get((code or "").strip().lower())
        if not record:
            raise LinkError("unknown link code")
        expires = float(record.get("expires") or 0)
        if expires and time.time() > expires:
            raise LinkError("this link has expired - create a new one on the PC")
        return record

    def list(self) -> list[dict]:
        return [self.public(r) for r in sorted(self.links.values(),
                                               key=lambda r: r.get("created", 0), reverse=True)]

    def revoke(self, code: str) -> bool:
        removed = self.links.pop((code or "").strip().lower(), None)
        if removed:
            self.save()
            return True
        return False

    # ------------------------------------------------------------------ redeem
    def redeem(self, code: str, password: str = "") -> dict:
        """Check code + password and return the token plus what it allows."""
        record = self.get(code)
        expected = record.get("password_hash") or ""
        if expected:
            supplied = _hash(password or "", record.get("salt", ""))
            if not hmac.compare_digest(supplied, expected):
                raise LinkError("wrong password for this link")
        record["used"] = int(record.get("used", 0)) + 1
        record["last_used"] = time.time()
        self.save()
        return {"code": record["code"], "token": record["token"],
                "scope": record.get("scope", "control"), "name": record.get("name", ""),
                "expires": record.get("expires", 0)}
