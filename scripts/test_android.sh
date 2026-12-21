#!/usr/bin/env bash
# Test the Android client's real Java code without a device.
#
#   ./scripts/test_android.sh
#
# 1. AutoLinkTest  - the pairing decisions, plain JVM, no Android types.
# 2. ClientHarness - the real Api.java + WsClient.java against a live server,
#                    with a fake OpenAI-compatible provider for the chat path.
#
# Needs a JDK (JAVA_HOME or javac on PATH) and python3. No Android SDK.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
JAVAC="${JAVA_HOME:+$JAVA_HOME/bin/}javac"
JAVA="${JAVA_HOME:+$JAVA_HOME/bin/}java"
# org.json (public domain) is vendored so CI never waits on Maven Central:
# a shared runner IP gets HTTP 429 often enough to matter.
JSON_JAR="${PCAUTO_JSON_JAR:-$ROOT/tests/android/lib/json-20240303.jar}"
JSON_URL="https://repo1.maven.org/maven2/org/json/json/20240303/json-20240303.jar"
OUT="$(mktemp -d)"
LOG="$(mktemp -d)"
SERVERS=()

cleanup() {
  for pid in "${SERVERS[@]:-}"; do
    [[ -n "${pid:-}" ]] && kill "$pid" 2>/dev/null || true
  done
  rm -rf "$OUT" "$LOG"
}
trap cleanup EXIT

free_port() {
  python3 - <<'PY'
import socket
s = socket.socket()
s.bind(("127.0.0.1", 0))
print(s.getsockname()[1])
s.close()
PY
}

if [[ ! -f "$JSON_JAR" ]]; then
  echo "==> fetching org.json (vendored copy is missing)"
  mkdir -p "$(dirname "$JSON_JAR")"
  for attempt in 1 2 3; do
    curl -fsSL -o "$JSON_JAR" "$JSON_URL" && break
    echo "   attempt $attempt failed, retrying"
    sleep $((attempt * 5))
  done
  [[ -s "$JSON_JAR" ]] || { echo "could not fetch $JSON_URL"; exit 1; }
fi

echo "==> compiling the app's client code"
"$JAVAC" -nowarn -d "$OUT" \
  "$ROOT"/tests/android/stubs/android/util/Base64.java \
  "$ROOT"/android/app/src/main/java/dev/pcauto/Api.java \
  "$ROOT"/android/app/src/main/java/dev/pcauto/WsClient.java \
  "$ROOT"/android/app/src/main/java/dev/pcauto/AutoLink.java \
  "$ROOT"/tests/android/ClientHarness.java \
  "$ROOT"/tests/android/dev/pcauto/AutoLinkTest.java \
  -cp "$JSON_JAR"

echo "==> pairing decisions"
"$JAVA" -cp "$OUT" dev.pcauto.AutoLinkTest

PORT="$(free_port)"
AI_PORT="$(free_port)"
CODE=481920
HOME_DIR="$LOG/home"
mkdir -p "$HOME_DIR"

echo "==> starting a server on :$PORT (dry run) and a fake provider on :$AI_PORT"
PCAUTO_HOME="$HOME_DIR" python3 -m pcauto.cli serve --dry-run --headless \
  --port "$PORT" --code "$CODE" > "$LOG/server.log" 2>&1 &
SERVERS+=("$!")
python3 "$ROOT/tests/android/fake_ai.py" --port "$AI_PORT" > "$LOG/fakeai.log" 2>&1 &
SERVERS+=("$!")

for _ in $(seq 1 60); do
  if curl -fsS "http://127.0.0.1:$PORT/api/health" > /dev/null 2>&1; then
    break
  fi
  sleep 0.5
done

TOKEN="$(python3 - "$PORT" "$CODE" <<'PY'
import json, sys, urllib.request
port, code = sys.argv[1], sys.argv[2]
req = urllib.request.Request(f"http://127.0.0.1:{port}/api/pair",
                             data=json.dumps({"code": code, "client": "setup"}).encode(),
                             headers={"Content-Type": "application/json"})
print(json.load(urllib.request.urlopen(req, timeout=10))["token"])
PY
)"
python3 - "$PORT" "$AI_PORT" "$TOKEN" <<'PY'
import json, sys, urllib.request
port, ai_port, token = sys.argv[1], sys.argv[2], sys.argv[3]
body = json.dumps({"provider": "custom", "base_url": f"http://127.0.0.1:{ai_port}/v1",
                   "api_key": "test-key", "model": "fake-1"}).encode()
req = urllib.request.Request(f"http://127.0.0.1:{port}/api/ai/config", data=body,
                             headers={"Content-Type": "application/json",
                                      "Authorization": f"Bearer {token}"})
status = json.load(urllib.request.urlopen(req, timeout=15))
assert status["admin"] and status["enabled"], status
print("==> fake provider configured, token is admin")
PY

echo "==> running the client harness"
"$JAVA" -cp "$OUT:$JSON_JAR" ClientHarness 127.0.0.1 "$PORT" "$CODE"
