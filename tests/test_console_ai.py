"""The `ai ...` console commands, run against a fake provider."""
from __future__ import annotations

import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

from pcauto.core import ai as ai_mod
from pcauto.core import links as links_mod
from pcauto.desktop.console import Console


class FakeProvider(BaseHTTPRequestHandler):
    script: list[dict] = []
    requests: list[dict] = []

    def do_POST(self):  # noqa: N802
        length = int(self.headers.get("Content-Length", 0))
        FakeProvider.requests.append(json.loads(self.rfile.read(length) or b"{}"))
        reply = FakeProvider.script.pop(0) if FakeProvider.script else {"content": "ok"}
        raw = json.dumps({"model": "fake-1", "choices": [{"message": reply}]}).encode()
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
    threading.Thread(target=server.serve_forever, daemon=True).start()
    FakeProvider.script = []
    FakeProvider.requests = []
    yield f"http://127.0.0.1:{server.server_port}/v1"
    server.shutdown()
    server.server_close()


@pytest.fixture()
def console(runtime, provider, tmp_path):
    runtime.ai = ai_mod.AIConfig(provider="custom", base_url=provider, api_key="k", model="fake-1")
    runtime.links = links_mod.LinkStore(tmp_path)
    runtime.ai.save = lambda home=None: tmp_path / "ai.json"  # never touch the real home
    return Console(runtime)


def test_ai_status_shows_provider_and_hint(console, capsys):
    assert console.execute("ai status") is True
    out = capsys.readouterr().out
    assert "custom" in out
    assert "fake-1" in out
    assert "ai key openai" in out


def test_ai_providers_lists_every_preset(console, capsys):
    console.execute("ai providers")
    out = capsys.readouterr().out
    for name in ("openai", "openrouter", "groq", "anthropic", "gemini", "ollama"):
        assert name in out


def test_ai_key_saves_and_tests(console, runtime, capsys):
    FakeProvider.script = [{"content": "ready"}]
    assert console.execute("ai key custom fake-secret") is True
    out = capsys.readouterr().out
    assert "saved" in out and "ready" in out
    assert runtime.ai.api_key == "fake-secret"
    assert "fake-secret" not in json.dumps(runtime.ai.public())


def test_ai_control_toggles(console, runtime, capsys):
    console.execute("ai control off")
    assert runtime.ai.allow_control is False
    console.execute("ai control on")
    assert runtime.ai.allow_control is True
    assert "enabled" in capsys.readouterr().out


def test_ai_link_prints_code_and_qr(console, runtime, capsys):
    assert console.execute("ai link hunter2 30") is True
    out = capsys.readouterr().out
    assert "link code" in out
    assert "pcauto://ai?" in out
    assert "/ai/link?code=" in out
    assert "██" in out  # the terminal QR
    links = runtime.links.list()
    assert links and links[0]["password"] is True
    assert links[0]["expires"] > 0


def test_ai_link_without_password(console, runtime):
    console.execute("ai link")
    assert runtime.links.list()[0]["password"] is False


def test_ai_chat_uses_the_model(console, capsys):
    FakeProvider.script = [{"content": "hello human"}]
    console.execute("ai chat hello there")
    out = capsys.readouterr().out
    assert "ai> hello human" in out


def test_ai_chat_reports_tool_calls(console, runtime, capsys):
    runtime.plugins.set_enabled("pc_status", True)
    FakeProvider.script = [
        {"content": "", "tool_calls": [{"id": "c1", "type": "function",
                                        "function": {"name": "pc_status", "arguments": "{}"}}]},
        {"content": "all good"},
    ]
    console.execute("ai chat status please")
    out = capsys.readouterr().out
    assert "tool pc_status: ok" in out
    assert "all good" in out


def test_ai_plugins_and_toggle(console, capsys):
    console.execute("ai plugins")
    out = capsys.readouterr().out
    assert "pc_task" in out
    console.execute("ai plugin type_text off")
    assert "disabled" in capsys.readouterr().out


def test_ai_revoke(console, runtime, capsys):
    console.execute("ai link")
    code = runtime.links.list()[0]["code"]
    console.execute(f"ai revoke {code}")
    assert "revoked" in capsys.readouterr().out
    assert code not in [link["code"] for link in runtime.links.list()]


def test_ai_bad_subcommand_prints_usage(console, capsys):
    console.execute("ai nonsense")
    assert "usage: ai" in capsys.readouterr().out


def test_ai_unknown_provider_key(console, capsys):
    console.execute("ai key nope abc")
    assert "unknown provider" in capsys.readouterr().out
