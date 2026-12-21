from __future__ import annotations

import os
import sys
import tempfile

import pytest
from PIL import Image

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

os.environ.setdefault("PCAUTO_HOME", tempfile.mkdtemp(prefix="pcauto-test-"))

from pcauto.config import Config  # noqa: E402
from pcauto.core.agent import Agent  # noqa: E402
from pcauto.core.backend import DryRunBackend  # noqa: E402
from pcauto.core.capture import encode_jpeg  # noqa: E402
from pcauto.core.executor import Executor  # noqa: E402
from pcauto.core.hud import NullHud  # noqa: E402
from pcauto.core.llm import LLMClient, LLMConfig  # noqa: E402
from pcauto.core.safety import Guard  # noqa: E402
from pcauto.server.app import Runtime  # noqa: E402
from pcauto.server.hub import Hub  # noqa: E402


class FakeCapture:
    """Synthetic 1280x720 desktop so tests never need a display."""

    def __init__(self, colour=(30, 30, 40)):
        self.colour = colour
        self.grabs = 0

    def grab(self):
        self.grabs += 1
        image = Image.new("RGB", (1280, 720), self.colour)
        return image

    def size(self):
        return 1280, 720

    def close(self):
        pass

    def jpeg(self, quality=70):
        payload, w, h = encode_jpeg(self.grab(), quality, 800)
        return payload, w, h


@pytest.fixture()
def runtime():
    config = Config()
    config.host = "127.0.0.1"
    config.port = 8799
    config.pairing_code = "424242"
    config.guard_mode = "auto"
    config.fps = 30
    config.uploads_dir = tempfile.mkdtemp(prefix="pcauto-uploads-")

    capture = FakeCapture()
    hub = Hub(config)
    guard = Guard(mode="auto", emit=hub.emit)
    backend = DryRunBackend()
    hud = NullHud()
    executor = Executor(backend, guard, emit=hub.emit, hud=hud, capture=capture,
                        respect_user_input=False)
    agent = Agent(capture, executor, guard, llm=LLMClient(LLMConfig(api_key="")),
                  emit=hub.emit, think_delay=0)
    runtime = Runtime(config, hub, agent, executor, capture, hud)
    hub.bind(agent, executor, hud)
    runtime.backend = backend
    runtime.agent_events = []
    hub.emit = lambda message: runtime.agent_events.append(message)  # type: ignore[assignment]
    return runtime
