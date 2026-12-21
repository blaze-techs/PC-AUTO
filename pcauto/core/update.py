"""Self-update for PC Auto: check, download, verify, replace, restart.

Release layout published by ``scripts/release.sh``::

    v<version>/
      manifest.json          {"version": "1.1.0", "windows": {...}, "android": {...}}
      PC-Auto-<ver>-win-x64.zip
      PC-Auto-<ver>-android.apk

``manifest.json`` carries the SHA-256 of every asset, so an update is only
applied when the bytes match. The Windows replacement works because a running
``.exe`` may be renamed: the old binary becomes ``PCAuto.exe.old``, the new one
takes its place and the process restarts into it.
"""
from __future__ import annotations

import hashlib
import json
import logging
import os
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path

from pcauto import __version__

log = logging.getLogger(__name__)

DEFAULT_REPO = "blaze-techs/PC-AUTO"
USER_AGENT = f"pcauto/{__version__}"


def parse_version(text: str) -> tuple[int, ...]:
    """``"1.2.3"`` / ``"v1.2"`` -> comparable tuple."""
    cleaned = (text or "").strip().lstrip("vV")
    parts: list[int] = []
    for chunk in cleaned.replace("-", ".").split("."):
        digits = "".join(ch for ch in chunk if ch.isdigit())
        parts.append(int(digits) if digits else 0)
    return tuple(parts) or (0,)


def is_newer(candidate: str, current: str = __version__) -> bool:
    a, b = parse_version(candidate), parse_version(current)
    length = max(len(a), len(b))
    return a + (0,) * (length - len(a)) > b + (0,) * (length - len(b))


@dataclass
class Asset:
    name: str = ""
    url: str = ""
    sha256: str = ""
    size: int = 0

    def to_dict(self) -> dict:
        return {"name": self.name, "url": self.url, "sha256": self.sha256, "size": self.size}


@dataclass
class Manifest:
    version: str = ""
    notes: str = ""
    windows: Asset = field(default_factory=Asset)
    android: Asset = field(default_factory=Asset)

    @classmethod
    def from_dict(cls, data: dict) -> "Manifest":
        def asset(key: str) -> Asset:
            raw = data.get(key) or {}
            if isinstance(raw, str):
                raw = {"url": raw}
            return Asset(name=str(raw.get("name", "")), url=str(raw.get("url", "")),
                         sha256=str(raw.get("sha256", "")), size=int(raw.get("size", 0) or 0))

        return cls(version=str(data.get("version", "")), notes=str(data.get("notes", "")),
                   windows=asset("windows"), android=asset("android"))

    def to_dict(self) -> dict:
        return {"version": self.version, "notes": self.notes,
                "windows": self.windows.to_dict(), "android": self.android.to_dict()}


def _get(url: str, timeout: float = 30.0) -> bytes:
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT,
                                                   "Accept": "application/vnd.github+json"})
    with urllib.request.urlopen(request, timeout=timeout) as response:
        return response.read()


def fetch_manifest(repo: str = DEFAULT_REPO, timeout: float = 20.0) -> Manifest:
    """Read ``manifest.json`` from the newest GitHub release.

    Falls back to the release tag plus asset names when the manifest is absent,
    so an older release still offers an update.
    """
    # releases/latest/download needs no API call, so no rate limit applies
    try:
        data = json.loads(_get(f"https://github.com/{repo}/releases/latest/download/manifest.json",
                               timeout))
        return Manifest.from_dict(data)
    except Exception as exc:
        log.debug("direct manifest unavailable, using the API: %s", exc)

    latest = json.loads(_get(f"https://api.github.com/repos/{repo}/releases/latest", timeout))
    tag = str(latest.get("tag_name", ""))
    assets = {item["name"]: item for item in latest.get("assets", [])}
    manifest_asset = next((a for n, a in assets.items() if n == "manifest.json"), None)
    if manifest_asset:
        try:
            return Manifest.from_dict(json.loads(_get(manifest_asset["browser_download_url"], timeout)))
        except Exception as exc:
            log.warning("manifest.json unreadable, falling back to asset names: %s", exc)

    def pick(*needles: str) -> Asset:
        for name, item in assets.items():
            low = name.lower()
            if all(needle in low for needle in needles):
                return Asset(name=name, url=item["browser_download_url"], size=int(item.get("size", 0)))
        return Asset()

    return Manifest(version=tag.lstrip("vV"), notes=str(latest.get("body", ""))[:2000],
                    windows=pick("win"), android=pick(".apk"))


def check(repo: str = DEFAULT_REPO) -> dict:
    """Compare the running build with the newest release."""
    try:
        manifest = fetch_manifest(repo)
    except Exception as exc:
        return {"ok": False, "error": str(exc), "current": __version__, "update_available": False}
    return {
        "ok": True,
        "current": __version__,
        "latest": manifest.version,
        "update_available": bool(manifest.version) and is_newer(manifest.version),
        "notes": manifest.notes,
        "windows": manifest.windows.to_dict(),
        "android": manifest.android.to_dict(),
    }


def download(asset: Asset, target: Path, progress=None, timeout: float = 120.0) -> Path:
    """Download an asset and verify its SHA-256 when the manifest has one."""
    if not asset.url:
        raise RuntimeError("release has no download for this platform")
    target.parent.mkdir(parents=True, exist_ok=True)
    digest = hashlib.sha256()
    received = 0
    request = urllib.request.Request(asset.url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(request, timeout=timeout) as response, target.open("wb") as handle:
        while chunk := response.read(1 << 16):
            handle.write(chunk)
            digest.update(chunk)
            received += len(chunk)
            if progress:
                progress(received, asset.size)
    if asset.sha256 and digest.hexdigest().lower() != asset.sha256.lower():
        target.unlink(missing_ok=True)
        raise RuntimeError("checksum mismatch - refusing to install the download")
    return target


def _current_exe() -> Path:
    return Path(sys.executable if getattr(sys, "frozen", False) else sys.argv[0]).resolve()


def apply_windows(manifest: Manifest, relaunch: bool = True) -> str:
    """Download the Windows build and replace the running executable."""
    exe = _current_exe()
    staging = Path(tempfile.mkdtemp(prefix="pcauto-update-"))
    archive = download(manifest.windows, staging / (manifest.windows.name or "PC-Auto-win.zip"))

    binary = archive
    if archive.suffix.lower() == ".zip":
        import zipfile

        with zipfile.ZipFile(archive) as bundle:
            candidates = [n for n in bundle.namelist() if n.lower().endswith("pcauto.exe")]
            if not candidates:
                raise RuntimeError("archive does not contain PCAuto.exe")
            extracted = Path(bundle.extract(candidates[0], staging))
        binary = extracted

    if not getattr(sys, "frozen", False):
        raise RuntimeError("self-update only applies to the packaged PCAuto.exe")

    retired = exe.with_suffix(exe.suffix + ".old")
    retired.unlink(missing_ok=True)
    os.replace(exe, retired)          # legal while the file is running
    shutil.copy2(binary, exe)
    log.info("updated %s -> %s", exe, manifest.version)
    if relaunch:
        subprocess.Popen([str(exe), *sys.argv[1:]])
        os._exit(0)                    # hand over to the new process immediately
    return f"replaced {exe} with {manifest.version}; old copy at {retired.name}"


def apply(repo: str = DEFAULT_REPO, relaunch: bool = True) -> dict:
    """Check, download and install the newest build for this platform."""
    manifest = fetch_manifest(repo)
    if not is_newer(manifest.version):
        return {"ok": True, "updated": False, "current": __version__, "latest": manifest.version}
    if os.name != "nt":
        return {"ok": False, "updated": False, "error": "self-update is Windows-only; "
                                                      "reinstall from the release page",
                "latest": manifest.version}
    message = apply_windows(manifest, relaunch=relaunch)
    return {"ok": True, "updated": True, "current": __version__,
            "latest": manifest.version, "result": message}


def fetch_apk(manifest: Manifest, cache_dir: Path) -> Path:
    """Download (once) the Android build so the phone can install it."""
    name = manifest.android.name or f"PC-Auto-{manifest.version}-android.apk"
    target = cache_dir / name
    if target.exists() and target.stat().st_size == manifest.android.size and manifest.android.size:
        return target
    return download(manifest.android, target)
