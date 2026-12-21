"""Minimal OpenAI-compatible server for tests/android/ClientHarness.

Answers the first turn with a pc_status tool call and the second with text, so
the harness exercises both the tool path and the final reply. Standard library
only.
"""
import argparse
import json
from http.server import BaseHTTPRequestHandler, HTTPServer


class Handler(BaseHTTPRequestHandler):
    def do_POST(self):
        length = int(self.headers.get("Content-Length", 0))
        body = json.loads(self.rfile.read(length) or b"{}")
        tools = body.get("tools") or []
        messages = body.get("messages") or []
        if tools and not any(m.get("role") == "tool" for m in messages):
            message = {"role": "assistant", "content": "", "tool_calls": [
                {"id": "call_1", "type": "function",
                 "function": {"name": "pc_status", "arguments": "{}"}}]}
        else:
            message = {"role": "assistant", "content": "Notepad is open; the PC is idle."}
        raw = json.dumps({"model": "fake-1", "choices": [{"message": message}]}).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def log_message(self, *args):
        pass


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", type=int, default=8898)
    args = parser.parse_args()
    HTTPServer(("127.0.0.1", args.port), Handler).serve_forever()
