import asyncio
import json
import time

import pytest
from fastapi.testclient import TestClient

from pcauto.protocol import decode_frame_header, encode_frame
from pcauto.server.app import create_app


@pytest.fixture()
def client(runtime):
    app = create_app(runtime)
    with TestClient(app) as test_client:
        yield test_client


def pair(client, code="424242"):
    response = client.post("/api/pair", json={"code": code, "client": "pytest"})
    return response


def test_health_and_info(client):
    assert client.get("/api/health").json()["ok"] is True
    info = client.get("/api/info").json()
    assert info["code"] == "424242"
    assert info["port"] == 8799


def test_pairing_rejects_wrong_code(client):
    response = pair(client, "000000")
    assert response.status_code == 403
    assert "wrong pairing code" in response.json()["detail"]


def test_pairing_returns_token(client):
    token = pair(client).json()["token"]
    assert len(token) > 20
    headers = {"Authorization": f"Bearer {token}"}
    assert client.get("/api/state", headers=headers).status_code == 200
    assert client.get("/api/state").status_code == 401


def test_prompt_endpoint_queues_task(client, runtime):
    token = pair(client).json()["token"]
    headers = {"Authorization": f"Bearer {token}"}
    response = client.post("/api/command", json={"text": "open notepad and type hi"}, headers=headers)
    assert response.status_code == 200
    task_id = response.json()["task_id"]
    deadline = time.time() + 8
    while time.time() < deadline:
        state = client.get("/api/state", headers=headers).json()
        if state["agent"]["state"] == "idle" and runtime.agent.tasks:
            break
        time.sleep(0.05)
    assert runtime.agent.tasks[0].task_id == task_id
    assert runtime.agent.tasks[0].status == "done"


def test_upload_script_then_run(client, runtime):
    token = pair(client).json()["token"]
    headers = {"Authorization": f"Bearer {token}"}
    script = b'{"name":"demo","steps":[{"type":"click","x":5,"y":5},{"type":"wait","seconds":0.01}]}'
    upload = client.post("/api/upload", files={"file": ("demo.pcascript", script)}, headers=headers)
    assert upload.status_code == 200
    body = upload.json()
    assert body["kind"] == "script"
    run = client.post("/api/command", json={"upload_id": body["upload_id"]}, headers=headers)
    assert run.status_code == 200
    assert run.json()["steps"] == 2


def test_screenshot_endpoint(client):
    token = pair(client).json()["token"]
    response = client.get("/api/screenshot.jpg", headers={"Authorization": f"Bearer {token}"})
    assert response.status_code == 200
    assert response.headers["content-type"] == "image/jpeg"
    assert response.content[:2] == b"\xff\xd8"


def test_websocket_requires_token(client):
    with pytest.raises(Exception):
        with client.websocket_connect("/ws/remote?token=nope") as ws:
            ws.receive_text()


def test_websocket_prompt_streams_events(client, runtime):
    token = pair(client).json()["token"]
    with client.websocket_connect(f"/ws/remote?token={token}") as ws:
        first = json.loads(ws.receive_text())
        assert first["t"] == "state"
        ws.send_text(json.dumps({"t": "prompt", "text": "open notepad and type hello"}))
        seen = set()
        deadline = time.time() + 10
        while time.time() < deadline:
            message = json.loads(ws.receive_text())
            seen.add(message["t"])
            if message["t"] == "task" and message.get("status") == "done":
                break
        assert "step" in seen
        assert "task" in seen
        assert "log" in seen


def test_control_actions(client):
    token = pair(client).json()["token"]
    headers = {"Authorization": f"Bearer {token}"}
    assert client.post("/api/control", json={"action": "stop"}, headers=headers).status_code == 200
    assert client.post("/api/control", json={"action": "bogus"}, headers=headers).status_code == 400


def test_hub_fanout_uses_protocol_frames(runtime):
    class FakeSocket:
        def __init__(self):
            self.texts = []
            self.binaries = []

        async def send_text(self, payload):
            self.texts.append(payload)

        async def send_bytes(self, payload):
            self.binaries.append(payload)

    socket = FakeSocket()
    runtime.hub.remotes.add(socket)

    async def scenario():
        runtime.hub.attach_loop(asyncio.get_running_loop())
        runtime.hub.publish_frame(b"jpegbytes", {"seq": 3, "w": 100, "h": 50, "quality": 70})
        await asyncio.sleep(0.05)

    asyncio.run(scenario())
    assert socket.binaries
    meta, payload = decode_frame_header(socket.binaries[0])
    assert meta["seq"] == 3 and payload == b"jpegbytes"


def test_gamepad_endpoints(client):
    token = pair(client).json()["token"]
    headers = {"Authorization": f"Bearer {token}"}

    status = client.get("/api/gamepad", headers=headers)
    assert status.status_code == 200
    assert status.json()["backend"] in {"dry", "vigem", "vjoy"}

    press = client.post("/api/gamepad", headers=headers, json={"kind": "button", "button": "a"})
    assert press.status_code == 200
    assert "a" in press.json()["state"]["buttons"]

    release = client.post("/api/gamepad", headers=headers,
                          json={"kind": "button", "button": "a", "pressed": False})
    assert "a" not in release.json()["state"]["buttons"]

    stick = client.post("/api/gamepad", headers=headers,
                        json={"kind": "stick", "stick": "left", "x": 0.5, "y": -0.5})
    assert stick.json()["state"]["left_stick"] == [0.5, -0.5]

    bad = client.post("/api/gamepad", headers=headers, json={"kind": "button", "button": "nope"})
    assert bad.status_code == 400


def test_gamepad_requires_token(client):
    assert client.get("/api/gamepad").status_code == 401
    assert client.post("/api/gamepad", json={"kind": "button", "button": "a"}).status_code == 401


def test_gamepad_profile_upload(client):
    token = pair(client).json()["token"]
    headers = {"Authorization": f"Bearer {token}"}
    vcd = (
        'Binding.Bind0.Input.Device.Name = "Keyboard"\n'
        "Binding.Bind0.Input.Control = 1\n"
        "Binding.Bind0.Input.Number = 106\n"
        'Binding.Bind0.Output.Device.Name = "vXbox 1"\n'
        "Binding.Bind0.Output.Control = 1\n"
        "Binding.Bind0.Output.Number = 4096\n"
    )
    response = client.post("/api/gamepad/profile", headers=headers,
                           files={"file": ("pad.vcd", vcd, "text/plain")})
    assert response.status_code == 200
    body = response.json()
    assert body["profile"]["name"] == "pad"
    assert body["profile"]["bindings"][0]["value"] == "a"


def test_anydesk_status_endpoint(client):
    token = pair(client).json()["token"]
    headers = {"Authorization": f"Bearer {token}"}
    info = client.get("/api/remote/anydesk", headers=headers).json()
    assert "installed" in info and "id" in info
    if not info["installed"]:
        assert info["hint"]
