"""One code from PCAuto.exe = admin. No second linking step for the phone."""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from pcauto.core import ai as ai_mod
from pcauto.core import links as links_mod
from pcauto.server.app import ADMIN_CAPS, create_app


@pytest.fixture()
def client(runtime, tmp_path):
    runtime.links = links_mod.LinkStore(tmp_path)
    runtime.ai = ai_mod.AIConfig(provider="custom", base_url="http://127.0.0.1:9/v1",
                                 api_key="k", model="fake-1")
    app = create_app(runtime)
    with TestClient(app) as test_client:
        yield test_client


def _pair(client) -> dict:
    response = client.post("/api/pair", json={"code": "424242", "client": "phone"})
    assert response.status_code == 200
    return response.json()


def test_pairing_grants_admin_and_lists_capabilities(client):
    data = _pair(client)
    assert data["scope"] == "admin"
    assert data["admin"] is True
    assert set(data["caps"]) == set(ADMIN_CAPS)
    for cap in ("screen", "input", "power", "ai", "ai_control", "camera", "files"):
        assert cap in data["caps"]
    assert data["ai"]["linked"] is True


def test_pairing_token_reaches_every_feature(client):
    token = _pair(client)["token"]
    auth = {"Authorization": f"Bearer {token}"}
    for path in ("/api/state", "/api/power", "/api/ai", "/api/gamepad", "/api/camera/status",
                 "/api/update", "/api/remote/anydesk", "/api/discover"):
        assert client.get(path, headers=auth).status_code == 200, path


def test_ai_status_tells_the_app_no_link_is_needed(client):
    token = _pair(client)["token"]
    data = client.get("/api/ai", headers={"Authorization": f"Bearer {token}"}).json()
    assert data["admin"] is True
    assert data["scope"] == "admin"
    assert data["needs_link"] is False
    assert data["can_control"] is True


def test_paired_phone_can_act_even_when_ai_control_is_on(client):
    token = _pair(client)["token"]
    auth = {"Authorization": f"Bearer {token}"}
    client.post("/api/ai/config", json={"allow_control": True}, headers=auth)
    assert client.get("/api/ai", headers=auth).json()["can_control"] is True


def test_ai_control_off_is_reported(client):
    token = _pair(client)["token"]
    auth = {"Authorization": f"Bearer {token}"}
    client.post("/api/ai/config", json={"allow_control": False}, headers=auth)
    assert client.get("/api/ai", headers=auth).json()["can_control"] is False


def test_chat_scoped_link_cannot_control_but_admin_can(client, runtime, monkeypatch):
    seen: list[bool] = []

    def fake_chat(text, client_id, control=None, reset=False):
        seen.append(bool(control))
        return {"reply": "ok", "actions": [], "model": "fake-1", "control": bool(control)}

    monkeypatch.setattr(runtime, "ai_chat", fake_chat, raising=False)

    admin = _pair(client)["token"]
    record = runtime.links.create(name="tablet", scope="chat", password="")
    link_token = runtime.links.links[record["code"]]["token"]
    runtime.hub.issue_token("ai-link:tablet", scope="ai", token=link_token)

    client.post("/api/ai/chat", json={"text": "click save", "control": True},
                headers={"Authorization": f"Bearer {admin}"})
    client.post("/api/ai/chat", json={"text": "click save", "control": True},
                headers={"Authorization": f"Bearer {link_token}"})

    assert seen == [True, False]


def test_hub_treats_admin_as_a_superset(runtime):
    token = runtime.hub.pair("424242", "phone")
    assert runtime.hub.scope_of(token) == "admin"
    for scope in ("ai", "ai_control", "power", "files"):
        assert runtime.hub.auth(token, scope) is True
    assert runtime.hub.tokens[token]["admin"] is True


def test_legacy_remote_token_still_works(runtime):
    token = runtime.hub.issue_token("old-client", scope="remote")
    assert runtime.hub.auth(token, "ai_control") is True
    assert runtime.hub.scope_of(token) == "remote"


def test_ai_link_token_is_not_admin(runtime, tmp_path):
    runtime.links = links_mod.LinkStore(tmp_path)
    token = runtime.hub.issue_token("ai-link:x", scope="ai")
    assert runtime.hub.auth(token, "ai") is True
    assert runtime.hub.auth(token, "ai_control") is False
    assert runtime.hub.tokens[token]["admin"] is False
