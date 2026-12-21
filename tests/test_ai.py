"""AI linking, plugins and chat, against a fake OpenAI-compatible provider."""
from __future__ import annotations

import json
import threading
import time
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest
from fastapi.testclient import TestClient

from pcauto.core import ai as ai_mod
from pcauto.core import links as links_mod
from pcauto.core.plugins import PluginRegistry
from pcauto.server.app import create_app


class FakeProvider(BaseHTTPRequestHandler):
    """Serves /v1/chat/completions: one tool call, then a final answer."""

    script: list[dict] = []
    requests: list[dict] = []

    def do_POST(self):  # noqa: N802
        length = int(self.headers.get("Content-Length", 0))
        body = json.loads(self.rfile.read(length) or b"{}")
        FakeProvider.requests.append({"path": self.path, "body": body,
                                      "auth": self.headers.get("Authorization", "")})
        reply = FakeProvider.script.pop(0) if FakeProvider.script else {"content": "done"}
        payload = {"model": "fake-1", "choices": [{"message": reply}]}
        raw = json.dumps(payload).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def log_message(self, *_args):
        pass


@pytest.fixture()
def provider():
    server = HTTPServer(("127.0.0.1", 0), FakeProvider)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    FakeProvider.script = []
    FakeProvider.requests = []
    yield f"http://127.0.0.1:{server.server_port}/v1"
    server.shutdown()
    server.server_close()


@pytest.fixture()
def client(runtime):
    with TestClient(create_app(runtime)) as test_client:
        yield test_client


@pytest.fixture()
def headers(client):
    token = client.post("/api/pair", json={"code": "424242", "client": "pytest"}).json()["token"]
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture()
def configured(runtime, provider):
    runtime.ai.provider = "custom"
    runtime.ai.base_url = provider
    runtime.ai.api_key = "test-key"
    runtime.ai.model = "fake-1"
    runtime.ai.allow_control = True
    runtime.ai_sessions.clear()
    return runtime.ai


# ------------------------------------------------------------------- config
def test_config_masks_key_and_defaults():
    config = ai_mod.AIConfig(provider="openai", api_key="sk-abcdefghijklmnop")
    public = config.public()
    assert public["has_key"] is True
    assert "abcdefghijklmnop" not in json.dumps(public)
    assert public["key_hint"].endswith("mnop")


def test_unknown_provider_is_rejected():
    config = ai_mod.AIConfig()
    with pytest.raises(ai_mod.AIError):
        config.set_provider("does-not-exist")


def test_provider_presets_set_model_and_url():
    config = ai_mod.AIConfig()
    config.set_provider("anthropic")
    assert config.style == "anthropic"
    assert config.model.startswith("claude")
    assert config.base_url.endswith("/v1")


def test_disabled_without_key():
    config = ai_mod.AIConfig(provider="openai", api_key="")
    assert config.enabled is False
    config.set_provider("ollama")
    assert config.needs_key is False
    assert config.enabled is True


def test_config_round_trips_to_disk(tmp_path):
    config = ai_mod.AIConfig(provider="groq", api_key="secret-key-value", model="llama")
    path = config.save(tmp_path)
    assert path.exists()
    assert oct(path.stat().st_mode)[-3:] == "600"
    loaded = ai_mod.AIConfig.load(tmp_path)
    assert loaded.provider == "groq"
    assert loaded.model == "llama"
    assert loaded.api_key == "secret-key-value"


# -------------------------------------------------------------------- chat
def test_chat_calls_provider_and_returns_text(configured):
    FakeProvider.script = [{"content": "hello from the model"}]
    session = ai_mod.AISession(configured)
    result = session.ask("hi")
    assert result["reply"] == "hello from the model"
    assert result["actions"] == []
    assert FakeProvider.requests[0]["path"] == "/v1/chat/completions"
    assert FakeProvider.requests[0]["auth"] == "Bearer test-key"
    assert any(message["role"] == "system" for message in FakeProvider.requests[0]["body"]["messages"])


def test_chat_runs_a_tool_then_answers(configured, runtime):
    runtime.plugins = PluginRegistry(runtime=runtime)
    FakeProvider.script = [
        {"content": "", "tool_calls": [{"id": "call_1", "type": "function",
                                        "function": {"name": "pc_status", "arguments": "{}"}}]},
        {"content": "the PC is idle"},
    ]
    session = ai_mod.AISession(configured, plugins=runtime.plugins)
    result = session.ask("what is the PC doing?")
    assert result["reply"] == "the PC is idle"
    assert result["actions"][0]["tool"] == "pc_status"
    assert result["actions"][0]["result"]["ok"] is True
    second = FakeProvider.requests[1]["body"]["messages"]
    assert second[-1]["role"] == "tool"
    assert "guard" in second[-1]["content"]


def test_control_off_sends_no_tools(configured, runtime):
    runtime.plugins = PluginRegistry(runtime=runtime)
    FakeProvider.script = [{"content": "chat only"}]
    session = ai_mod.AISession(configured, plugins=runtime.plugins)
    session.ask("open notepad", allow_control=False)
    assert "tools" not in FakeProvider.requests[0]["body"]


def test_tool_error_is_reported_not_raised(configured, runtime):
    runtime.plugins = PluginRegistry(runtime=runtime)
    FakeProvider.script = [
        {"content": "", "tool_calls": [{"id": "c", "type": "function",
                                        "function": {"name": "no_such_tool", "arguments": "{}"}}]},
        {"content": "that tool does not exist"},
    ]
    session = ai_mod.AISession(configured, plugins=runtime.plugins)
    result = session.ask("do the impossible")
    assert result["actions"][0]["result"]["ok"] is False
    assert result["reply"] == "that tool does not exist"


def test_history_is_kept_for_follow_ups(configured):
    FakeProvider.script = [{"content": "first"}, {"content": "second"}]
    session = ai_mod.AISession(configured)
    session.ask("one")
    session.ask("two")
    sent = FakeProvider.requests[1]["body"]["messages"]
    assert [m["content"] for m in sent][-3:-1] == ["one", "first"]


# ----------------------------------------------------------------- plugins
def test_plugin_registry_lists_builtins(tmp_path):
    registry = PluginRegistry(home=tmp_path)
    names = registry.names()
    assert "pc_task" in names and "power" in names
    schema = registry.schema()
    assert all(entry["type"] == "function" for entry in schema)
    assert {entry["function"]["name"] for entry in schema} >= {"pc_task", "type_text"}


def test_user_plugin_from_file_runs_http(tmp_path, provider):
    folder = tmp_path / "plugins"
    folder.mkdir()
    (folder / "light.json").write_text(json.dumps({
        "name": "desk_light",
        "description": "Switch the light",
        "parameters": {"type": "object", "properties": {"on": {"type": "boolean"}}},
        "type": "http", "method": "POST", "url": "http://127.0.0.1:1/api/light",
    }), encoding="utf-8")
    registry = PluginRegistry(home=tmp_path)
    assert "desk_light" in registry.names()
    assert any(entry["function"]["name"] == "desk_light" for entry in registry.schema())
    result = registry.run("desk_light", {"on": True})
    assert result["ok"] is False  # nothing listens on port 1, but it is reported, not raised


def test_command_plugin_needs_allow_shell(tmp_path):
    folder = tmp_path / "plugins"
    folder.mkdir()
    (folder / "cmd.json").write_text(json.dumps({
        "name": "say_hi", "description": "echo", "type": "command",
        "command": "echo hi"}), encoding="utf-8")
    registry = PluginRegistry(home=tmp_path, allow_shell=False)
    assert not any(entry["function"]["name"] == "say_hi" for entry in registry.schema())
    with pytest.raises(Exception):
        registry.run("say_hi", {})


def test_plugin_can_be_disabled(tmp_path):
    registry = PluginRegistry(home=tmp_path)
    assert registry.enabled("pc_task")
    registry.set_enabled("pc_task", False)
    assert not registry.enabled("pc_task")
    assert not any(entry["function"]["name"] == "pc_task" for entry in registry.schema())


def test_power_plugin_needs_confirm(runtime):
    runtime.config.guard_mode = "confirm"
    registry = PluginRegistry(runtime=runtime)
    result = registry.run("power", {"action": "shutdown"})
    assert result["ok"] is False
    assert "confirm" in result["error"]


# ------------------------------------------------------------------- links
def test_link_create_and_redeem(tmp_path):
    store = links_mod.LinkStore(home=tmp_path)
    record = store.create(name="phone", scope="control", password="hunter2")
    assert record["password"] is True
    assert len(record["code"]) == 6
    with pytest.raises(links_mod.LinkError):
        store.redeem(record["code"], "wrong")
    redeemed = store.redeem(record["code"], "hunter2")
    assert redeemed["token"]
    assert redeemed["scope"] == "control"


def test_link_expiry(tmp_path):
    store = links_mod.LinkStore(home=tmp_path)
    record = store.create(ttl_seconds=-1)
    with pytest.raises(links_mod.LinkError) as error:
        store.redeem(record["code"])
    assert "expired" in str(error.value)


def test_link_revoke(tmp_path):
    store = links_mod.LinkStore(home=tmp_path)
    record = store.create()
    assert store.revoke(record["code"]) is True
    with pytest.raises(links_mod.LinkError):
        store.redeem(record["code"])


def test_password_hash_is_not_stored_plain(tmp_path):
    store = links_mod.LinkStore(home=tmp_path)
    record = store.create(password="hunter2")
    raw = (tmp_path / "links.json").read_text()
    assert "hunter2" not in raw
    assert store.links[record["code"]]["password_hash"]


# --------------------------------------------------------------- endpoints
def test_ai_status_requires_token(client):
    assert client.get("/api/ai").status_code == 401


def test_ai_status_lists_providers_and_plugins(client, headers):
    data = client.get("/api/ai", headers=headers).json()
    assert data["config"]["provider"]
    assert {entry["name"] for entry in data["providers"]} >= {"openai", "ollama", "anthropic"}
    assert any(plugin["name"] == "pc_task" for plugin in data["plugins"])


def test_ai_config_update(client, headers):
    response = client.post("/api/ai/config", headers=headers,
                           json={"provider": "ollama", "model": "llama3.2", "allow_control": False})
    assert response.status_code == 200
    config = response.json()["config"]
    assert config["provider"] == "ollama"
    assert config["model"] == "llama3.2"
    assert config["allow_control"] is False


def test_ai_config_rejects_unknown_provider(client, headers):
    response = client.post("/api/ai/config", headers=headers, json={"provider": "nope"})
    assert response.status_code == 400


def test_ai_chat_endpoint(client, headers, configured):
    FakeProvider.script = [{"content": "hi there"}]
    response = client.post("/api/ai/chat", headers=headers, json={"text": "hello"})
    assert response.status_code == 200
    body = response.json()
    assert body["reply"] == "hi there"
    assert body["provider"] == "custom"


def test_ai_chat_without_key_is_502(client, headers, runtime):
    runtime.ai.api_key = ""
    runtime.ai.provider = "openai"
    runtime.ai.base_url = "https://api.openai.com/v1"
    response = client.post("/api/ai/chat", headers=headers, json={"text": "hello"})
    assert response.status_code == 502
    assert "key" in response.json()["detail"]


def test_ai_link_endpoint_returns_qr_and_deep_link(client, headers):
    response = client.post("/api/ai/link", headers=headers, json={"password": "pw", "ttl": 600})
    assert response.status_code == 200
    body = response.json()
    assert body["deep_link"].startswith("pcauto://ai?")
    assert body["web_link"].endswith("/ai/link?code=" + body["code"])
    assert body["qr_png"].startswith("data:image/png;base64,")


def test_redeem_then_chat_with_link_token(client, headers, configured):
    link = client.post("/api/ai/link", headers=headers, json={}).json()
    redeemed = client.post("/api/ai/redeem", json={"code": link["code"]}).json()
    ai_headers = {"Authorization": f"Bearer {redeemed['token']}"}
    FakeProvider.script = [{"content": "linked chat works"}]
    response = client.post("/api/ai/chat", headers=ai_headers, json={"text": "hello"})
    assert response.status_code == 200
    assert response.json()["reply"] == "linked chat works"


def test_redeem_with_wrong_password_is_403(client, headers):
    link = client.post("/api/ai/link", headers=headers, json={"password": "right"}).json()
    response = client.post("/api/ai/redeem", json={"code": link["code"], "password": "wrong"})
    assert response.status_code == 403


def test_chat_scope_link_cannot_control(client, headers, configured, runtime):
    runtime.plugins = PluginRegistry(runtime=runtime)
    link = client.post("/api/ai/link", headers=headers, json={"scope": "chat"}).json()
    token = client.post("/api/ai/redeem", json={"code": link["code"]}).json()["token"]
    FakeProvider.script = [{"content": "chat only"}]
    response = client.post("/api/ai/chat", json={"text": "open notepad", "control": True},
                           headers={"Authorization": f"Bearer {token}"})
    assert response.status_code == 200
    assert "tools" not in FakeProvider.requests[0]["body"]


def test_link_page_asks_for_password(client, headers):
    link = client.post("/api/ai/link", headers=headers, json={"password": "pw"}).json()
    page = client.get(f"/ai/link?code={link['code']}")
    assert "needs a password" in page.text
    ok = client.post(f"/ai/link?code={link['code']}&password=pw")
    assert "Linked" in ok.text


def test_plugin_toggle_endpoint(client, headers):
    response = client.post("/api/ai/plugins/type_text", headers=headers, json={"enabled": False})
    assert response.status_code == 200
    assert response.json()["enabled"] is False
    client.post("/api/ai/plugins/type_text", headers=headers, json={"enabled": True})


def test_ai_test_endpoint(client, headers, configured):
    FakeProvider.script = [{"content": "ready"}]
    response = client.post("/api/ai/test", headers=headers)
    assert response.status_code == 200
    assert response.json()["reply"] == "ready"


def test_expired_link_cannot_redeem(client, headers):
    link = client.post("/api/ai/link", headers=headers, json={"ttl": 1}).json()
    time.sleep(1.1)
    response = client.post("/api/ai/redeem", json={"code": link["code"]})
    assert response.status_code == 403
