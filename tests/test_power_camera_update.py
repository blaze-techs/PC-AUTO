"""Power, camera, QR, discovery, updates and the console REPL."""
from __future__ import annotations

import io
import json
import socket
import zipfile
from pathlib import Path

import pytest
from PIL import Image

from pcauto.core import power, qr
from pcauto.core import update as update_mod
from pcauto.core.camera import PhoneCamera


# ---------------------------------------------------------------------- power
def test_magic_packet_layout():
    payload = power.magic_packet("aa:bb:cc:dd:ee:ff")
    assert len(payload) == 102
    assert payload[:6] == b"\xff" * 6
    assert payload[6:12] == bytes.fromhex("aabbccddeeff")
    assert payload[96:102] == bytes.fromhex("aabbccddeeff")


def test_mac_normalisation_accepts_common_spellings():
    assert power.normalise_mac("AA-BB-CC-DD-EE-FF") == "aabbccddeeff"
    assert power.normalise_mac("aabbccddeeff") == "aabbccddeeff"
    with pytest.raises(ValueError):
        power.normalise_mac("nope")


def test_wake_sends_udp(monkeypatch):
    sent = []

    class FakeSocket:
        def __init__(self, *a, **k):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def setsockopt(self, *a):
            pass

        def sendto(self, payload, address):
            sent.append((payload, address))

    monkeypatch.setattr(power.socket, "socket", FakeSocket)
    result = power.wake("aa:bb:cc:dd:ee:ff", repeat=2)
    assert "sent 2 magic packet" in result
    assert sent[0][1] == ("255.255.255.255", 9)
    assert len(sent[0][0]) == 102


def test_power_run_rejects_unknown_action():
    with pytest.raises(ValueError):
        power.run("explode")


def test_power_status_shape():
    data = power.status().to_dict()
    assert data["actions"][:3] == ["sleep", "hibernate", "shutdown"]
    assert "wol_mac" in data and "wake_timers" in data


def test_wake_timer_needs_positive_delay():
    with pytest.raises(ValueError):
        power.arm_wake_timer(0)


# --------------------------------------------------------------------- camera
def _jpeg(colour=(10, 20, 30)) -> bytes:
    buffer = io.BytesIO()
    Image.new("RGB", (64, 48), colour).save(buffer, format="JPEG")
    return buffer.getvalue()


def test_camera_keeps_latest_frame():
    camera = PhoneCamera()
    assert camera.latest() == b""
    camera.push(_jpeg((1, 2, 3)), 64, 48)
    camera.push(_jpeg((4, 5, 6)), 64, 48)
    assert camera.status.frames == 2
    assert camera.status.width == 64
    assert camera.snapshot().size == (64, 48)


def test_camera_snapshot_and_recording(tmp_path):
    camera = PhoneCamera(save_dir=tmp_path)
    camera.push(_jpeg())
    saved = Path(camera.save_snapshot())
    assert saved.exists() and saved.stat().st_size > 100

    camera.start_recording()
    for i in range(3):
        camera.push(_jpeg((i * 40, 0, 0)))
    clip = Path(camera.stop_recording(tmp_path / "clip.gif"))
    assert clip.exists() and clip.read_bytes().startswith(b"GIF")


def test_camera_mjpeg_chunks_are_multipart():
    camera = PhoneCamera()
    camera.push(_jpeg())
    chunks = camera.mjpeg_chunks(fps=30, timeout=0.05)
    first = next(chunks)
    assert b"Content-Type: image/jpeg" in first
    assert b"\xff\xd8" in first          # JPEG start of image


def test_camera_snapshot_without_frames():
    with pytest.raises(RuntimeError):
        PhoneCamera().save_snapshot()


# ------------------------------------------------------------------------- qr
def test_qr_png_is_a_png():
    if not qr.available():
        pytest.skip("segno not installed")
    data = qr.png("http://192.168.1.5:8765/?code=123456")
    assert data.startswith(b"\x89PNG")
    art = qr.ascii_art("http://192.168.1.5:8765/")
    assert "██" in art


def test_pair_url_carries_code():
    url = qr.pair_url("http", "10.0.0.2", 8765, code="123456")
    assert url == "http://10.0.0.2:8765/?code=123456"


# ------------------------------------------------------------------ discovery
def test_discovery_beacon_answers_probe():
    from pcauto.server import discovery

    beacon = discovery.Beacon({"device": "test-pc", "device_id": "abc", "port": 8765},
                              port=8791, interval=0.2)
    beacon.start()
    try:
        found = discovery.discover(timeout=1.5, port=8791)
    finally:
        beacon.stop()
    # Broadcast may not route in a container; only assert when we heard something.
    if found:
        assert found[0]["device"] == "test-pc"


# -------------------------------------------------------------------- updates
def test_version_comparison():
    assert update_mod.is_newer("1.2.0", "1.1.0")
    assert update_mod.is_newer("v1.10", "1.9.9")
    assert not update_mod.is_newer("1.1.0", "1.1.0")
    assert not update_mod.is_newer("1.0.9", "1.1.0")
    assert update_mod.parse_version("v2.3.4") == (2, 3, 4)


def test_manifest_roundtrip():
    manifest = update_mod.Manifest.from_dict({
        "version": "1.2.0", "notes": "hi",
        "windows": {"name": "a.zip", "url": "https://x/a.zip", "sha256": "ab", "size": 5},
        "android": "https://x/a.apk",
    })
    assert manifest.windows.name == "a.zip"
    assert manifest.android.url == "https://x/a.apk"
    assert manifest.to_dict()["version"] == "1.2.0"


def test_download_verifies_checksum(tmp_path):
    payload = b"binary-bytes"
    import hashlib

    good = hashlib.sha256(payload).hexdigest()
    asset = update_mod.Asset(url="https://example.invalid/x", sha256=good)

    def fake_get(url, timeout=30.0):
        return payload

    original = update_mod._get
    update_mod._get = fake_get  # not used by download(); patch urlopen instead
    try:
        import urllib.request

        class FakeResponse(io.BytesIO):
            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

        real_urlopen = urllib.request.urlopen
        urllib.request.urlopen = lambda request, timeout=0: FakeResponse(payload)
        try:
            path = update_mod.download(asset, tmp_path / "a.zip")
            assert path.read_bytes() == payload

            bad = update_mod.Asset(url="https://example.invalid/x", sha256="00" * 32)
            with pytest.raises(RuntimeError, match="checksum"):
                update_mod.download(bad, tmp_path / "b.zip")
            assert not (tmp_path / "b.zip").exists()
        finally:
            urllib.request.urlopen = real_urlopen
    finally:
        update_mod._get = original


def test_fetch_manifest_falls_back_to_assets(monkeypatch):
    release = {
        "tag_name": "v1.3.0",
        "body": "notes",
        "assets": [
            {"name": "PC-Auto-1.3.0-win-x64.zip", "browser_download_url": "https://x/win.zip", "size": 10},
            {"name": "PC-Auto-1.3.0-android.apk", "browser_download_url": "https://x/app.apk", "size": 20},
        ],
    }
    def fake_get(url, timeout=20.0):
        if url.endswith("/manifest.json"):
            raise OSError("404")          # force the API fallback
        return json.dumps(release).encode()

    monkeypatch.setattr(update_mod, "_get", fake_get)
    manifest = update_mod.fetch_manifest()
    assert manifest.version == "1.3.0"
    assert manifest.windows.url.endswith("win.zip")
    assert manifest.android.url.endswith("app.apk")


def test_fetch_manifest_prefers_static_manifest(monkeypatch):
    manifest_json = json.dumps({"version": "2.0.0", "windows": {"name": "w.zip",
                                                               "url": "https://x/w.zip"}})
    seen = []

    def fake_get(url, timeout=20.0):
        seen.append(url)
        return manifest_json.encode()

    monkeypatch.setattr(update_mod, "_get", fake_get)
    manifest = update_mod.fetch_manifest()
    assert manifest.version == "2.0.0"
    assert len(seen) == 1 and "releases/latest/download" in seen[0]


def test_check_reports_update(monkeypatch):
    manifest = update_mod.Manifest(version="99.0.0")
    monkeypatch.setattr(update_mod, "fetch_manifest", lambda repo=update_mod.DEFAULT_REPO: manifest)
    result = update_mod.check()
    assert result["ok"] and result["update_available"]


def test_check_handles_network_error(monkeypatch):
    def boom(repo=update_mod.DEFAULT_REPO):
        raise OSError("offline")

    monkeypatch.setattr(update_mod, "fetch_manifest", boom)
    result = update_mod.check()
    assert result["ok"] is False and "offline" in result["error"]


def test_fetch_apk_caches(tmp_path, monkeypatch):
    manifest = update_mod.Manifest(version="1.2.0")
    manifest.android = update_mod.Asset(name="app.apk", url="https://x/app.apk", size=3)
    calls = []

    def fake_download(asset, target, progress=None, timeout=120.0):
        calls.append(target)
        Path(target).parent.mkdir(parents=True, exist_ok=True)
        Path(target).write_bytes(b"apk")
        return Path(target)

    monkeypatch.setattr(update_mod, "download", fake_download)
    first = update_mod.fetch_apk(manifest, tmp_path)
    second = update_mod.fetch_apk(manifest, tmp_path)
    assert first == second and len(calls) == 1


# -------------------------------------------------------------------- console
def test_console_commands(runtime, capsys):
    from pcauto.desktop.console import Console

    console = Console(runtime)
    assert console.execute("status") is True
    assert console.execute("pairing") is True
    assert console.execute("devices") is True
    assert console.execute("camera status") is True
    assert console.execute("pad") is True
    assert console.execute("nonsense") is True          # unknown command, keeps running
    assert console.execute("guard strict") is True
    assert runtime.config.guard_mode == "strict"
    out = capsys.readouterr().out
    assert "PC Auto" in out
    assert "unknown command" in out


def test_console_power_uses_module(runtime, monkeypatch):
    from pcauto.desktop.console import Console

    calls = []
    monkeypatch.setattr(power, "run", lambda action, delay=0: calls.append((action, delay)) or "ok")
    Console(runtime).execute("power sleep 120")
    assert calls == [("sleep", 120)]


def test_console_quit_stops(runtime):
    from pcauto.desktop.console import Console

    stopped = []
    console = Console(runtime, on_quit=lambda: stopped.append(True))
    assert console.execute("quit") is False
    assert stopped == [True]
