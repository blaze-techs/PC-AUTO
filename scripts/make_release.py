#!/usr/bin/env python3
"""Collect build artifacts, write manifest.json and lay out a release.

    python scripts/make_release.py                 # from dist/windows + dist/android
    python scripts/make_release.py --version 1.1.0

Output (``dist/release/<version>/``)::

    manifest.json                     versions + sha256, read by the updaters
    PC-Auto-<ver>-win-x64.zip         PCAuto.exe, VirtualController.exe, TinyTask.exe
    PC-Auto-<ver>-android.apk         phone app

``manifest.json`` is what ``pcauto.core.update`` fetches, so an installed copy
can verify the download before replacing itself.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import shutil
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from pcauto.version import __version__  # noqa: E402

REPO = "blaze-techs/PC-AUTO"
WINDOWS_FILES = ("PCAuto.exe", "VirtualController.exe", "TinyTask.exe")


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        while chunk := handle.read(1 << 20):
            digest.update(chunk)
    return digest.hexdigest()


def find_windows(dist: Path) -> list[Path]:
    search = [dist / "windows", dist]
    found: list[Path] = []
    for name in WINDOWS_FILES:
        for directory in search:
            candidate = directory / name
            if candidate.exists():
                found.append(candidate)
                break
    return found


def find_apk(dist: Path) -> Path | None:
    for candidate in (dist / "android" / "PC-Auto.apk", dist / "PC-Auto.apk"):
        if candidate.exists():
            return candidate
    return None


def build(version: str, dist: Path, notes: str = "") -> dict:
    release = dist / "release" / version
    release.mkdir(parents=True, exist_ok=True)

    windows = find_windows(dist)
    if not windows:
        raise SystemExit(f"no Windows binaries in {dist}/windows - build them first")
    archive = release / f"PC-Auto-{version}-win-x64.zip"
    with zipfile.ZipFile(archive, "w", zipfile.ZIP_DEFLATED) as bundle:
        for binary in windows:
            bundle.write(binary, binary.name)

    manifest: dict = {
        "version": version,
        "notes": notes or f"PC Auto {version}",
        "windows": {
            "name": archive.name,
            "url": f"https://github.com/{REPO}/releases/download/v{version}/{archive.name}",
            "sha256": sha256(archive),
            "size": archive.stat().st_size,
        },
    }

    apk = find_apk(dist)
    if apk:
        target = release / f"PC-Auto-{version}-android.apk"
        shutil.copy2(apk, target)
        manifest["android"] = {
            "name": target.name,
            "url": f"https://github.com/{REPO}/releases/download/v{version}/{target.name}",
            "sha256": sha256(target),
            "size": target.stat().st_size,
        }
    else:
        print("! no APK found - the manifest will only offer the Windows build")

    (release / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    return manifest


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="lay out a PC Auto release")
    parser.add_argument("--version", default=__version__)
    parser.add_argument("--dist", default=str(ROOT / "dist"))
    parser.add_argument("--notes", default="")
    args = parser.parse_args(argv)

    manifest = build(args.version, Path(args.dist), args.notes)
    print(json.dumps(manifest, indent=2))
    print(f"\nrelease directory: {Path(args.dist) / 'release' / args.version}")
    print("upload with: gh release upload v{0} dist/release/{0}/* --clobber".format(args.version))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
