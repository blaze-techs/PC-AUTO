"""HTTP surface for the 1.1 features: power, camera, QR, updates, spacedesk."""
from __future__ import annotations

import base64
import io
import json
import time

import pytest
from fastapi.testclient import TestClient
from PIL import Image

from pcauto.core import power
from pcauto.core import update as update_mod
from pcauto.server.app import create_app


@pytest.fixture()
def client(runtime):
    app = create_app(runtime)
    with TestClient(app) as test_client:
        yield test_client


@pytest.fixture()
def headers(client):
    token = client.post("/api/pair", json={"code": "424242", "client": "pytest"}).json()["token"]
    return {"Authorization": f"Bearer {token}"}


def _jpeg(colour=(9, 9, 9)) -> bytes:
    buffer = io.BytesIO()
    Image.new("RGB", (32, 24), colour).save(buffer, format="JPEG")
    return buffer.getvalue()


def test_power_status_requires_token(client):
    assert client.get("/api/power").status_code == 401


def test_power_status_lists_actions(client, headers):
    data = client.get("/api/power", headers=headers).json()
    assert "sleep" in data["actions"]
    assert data["platform"]


def test_power_destructive_needs_confirm(client, headers, runtime):
    runtime.config.guard_mode = "confirm"
    response = client.post("/api/power", json={"action": "sleep"}, headers=headers)
    assert response.status_code == 428
    assert "confirm" in response.json()["detail"]
    assert client.post("/api/power", json={"action": "lock"}, headers=headers).status_code == 200


def test_power_action_runs(client, headers, monkeypatch):
    calls = []
    monkeypatch.setattr(power, "run", lambda action, delay=0: calls.append((action, delay)) or "sleeping")
    response = client.post("/api/power", json={"action": "sleep", "confirm": True}, headers=headers)
    assert response.status_code == 200
    assert response.json()["result"] == "sleeping"
    assert calls == [("sleep", 0)]


def test_power_wol_defaults_to_local_mac(client, headers, monkeypatch):
    monkeypatch.setattr(power, "wake", lambda mac, *a, **k: f"sent for {mac}")
    monkeypatch.setattr(power, "status", lambda: power.PowerStatus(macs=["aa:bb:cc:dd:ee:ff"]))
    data = client.post("/api/power", json={"action": "wol"}, headers=headers).json()
    assert data["result"] == "sent for aa:bb:cc:dd:ee:ff"


def test_power_unknown_action_rejected(client, headers):
    response = client.post("/api/power", json={"action": "launch_missiles"}, headers=headers)
    assert response.status_code == 400


def test_camera_push_and_fetch(client, headers):
    assert client.get("/api/camera/frame.jpg", headers=headers).status_code == 404
    payload = base64.b64encode(_jpeg()).decode()
    response = client.post("/api/camera/frame", json={"data": payload, "w": 32, "h": 24}, headers=headers)
    assert response.status_code == 200
    frame = client.get("/api/camera/frame.jpg", headers=headers)
    assert frame.status_code == 200
    assert frame.headers["content-type"] == "image/jpeg"
    status = client.get("/api/camera/status", headers=headers).json()
    assert status["has_frame"] and status["width"] == 32


def test_camera_stream_requires_token(client):
    assert client.get("/api/camera/stream.mjpg").status_code == 401


def test_camera_snapshot_writes_file(client, headers):
    client.post("/api/camera/frame", json={"data": base64.b64encode(_jpeg()).decode()}, headers=headers)
    data = client.get("/api/camera/snapshot.jpg", headers=headers).json()
    assert data["ok"] and data["path"].endswith(".jpg")


def test_qr_endpoint_serves_png(client):
    if not __import__("pcauto.core.qr", fromlist=["available"]).available():
        pytest.skip("segno not installed")
    response = client.get("/api/qr.png")
    assert response.status_code == 200
    assert response.content.startswith(b"\x89PNG")
    assert "code=424242" in response.headers["x-pair-url"]


def test_info_advertises_new_features(client):
    data = client.get("/api/info").json()
    for feature in ("power", "camera", "update", "qr", "discovery", "spacedesk"):
        assert feature in data["features"]


def test_update_check_endpoint(client, headers, monkeypatch):
    monkeypatch.setattr(update_mod, "check", lambda: {"ok": True, "current": "1.1.0",
                                                      "latest": "1.1.0", "update_available": False})
    data = client.get("/api/update", headers=headers).json()
    assert data["latest"] == "1.1.0"


def test_update_apply_needs_confirm(client, headers):
    response = client.post("/api/update/apply", json={}, headers=headers)
    assert response.status_code == 428


def test_update_push_broadcasts(client, headers, monkeypatch, runtime):
    events = []
    runtime.hub.emit = lambda message: events.append(message)  # type: ignore[assignment]
    monkeypatch.setattr(update_mod, "check", lambda: {"ok": True, "current": "1.1.0", "latest": "1.2.0",
                                                      "update_available": True, "notes": "x"})
    data = client.post("/api/update/push", json={}, headers=headers).json()
    assert data["ok"] is True
    assert events and events[0]["t"] == "update"
    assert events[0]["version"] == "1.2.0"


def test_spacedesk_status(client, headers):
    data = client.get("/api/remote/spacedesk", headers=headers).json()
    assert "installed" in data and "service" in data


def test_discover_info(client, headers):
    data = client.get("/api/discover", headers=headers).json()
    assert data["port"] == 8766 and data["magic"] == "PCAUTO1"


def test_websocket_accepts_camera_frames(client):
    token = client.post("/api/pair", json={"code": "424242", "client": "pytest"}).json()["token"]
    payload = base64.b64encode(_jpeg()).decode()
    with client.websocket_connect(f"/ws/remote?token={token}") as ws:
        assert json.loads(ws.receive_text())["t"] == "state"
        ws.send_text(json.dumps({"t": "camera", "data": payload, "w": 32, "h": 24}))
        ws.send_text(json.dumps({"t": "power", "action": "lock", "confirm": True}))
        found = False
        deadline = time.time() + 10
        while time.time() < deadline and not found:
            message = json.loads(ws.receive_text())
            if message["t"] == "log" and "power" in message.get("text", ""):
                found = True
        assert found
    status = client.get("/api/camera/status", headers={"Authorization": f"Bearer {token}"}).json()
    assert status["has_frame"]


def test_websocket_power_requires_confirm_in_confirm_mode(client, runtime):
    token = client.post("/api/pair", json={"code": "424242", "client": "pytest"}).json()["token"]
    runtime.config.guard_mode = "confirm"
    with client.websocket_connect(f"/ws/remote?token={token}") as ws:
        assert json.loads(ws.receive_text())["t"] == "state"
        ws.send_text(json.dumps({"t": "power", "action": "shutdown"}))
        error = None
        deadline = time.time() + 10
        while time.time() < deadline and error is None:
            message = json.loads(ws.receive_text())
            if message["t"] == "error":
                error = message
        assert error is not None and "confirmation" in error["text"]
