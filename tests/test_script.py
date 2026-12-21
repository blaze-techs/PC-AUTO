import time

from pcauto.core.actions import Action
from pcauto.core.script import Script, load, parse_text, run


SCRIPT_TEXT = """
# demo
open notepad
wait 0.1
type "hello"
key ctrl+s
"""


def test_parse_text_script(tmp_path):
    script = parse_text(SCRIPT_TEXT, name="demo")
    assert script.name == "demo"
    assert [a.type for a in script.steps] == ["open", "wait", "type", "key"]


def test_roundtrip_json(tmp_path):
    script = Script(name="roundtrip", steps=[Action.make("click", x=5, y=6),
                                             Action.make("type", text="ok")])
    path = script.save(tmp_path / "s.pcascript")
    loaded = load(path)
    assert loaded.name == "roundtrip"
    assert loaded.steps[0].params["x"] == 5
    assert loaded.steps[1].params["text"] == "ok"


def test_lines_export():
    script = Script(name="x", steps=[Action.make("click", x=1, y=2, clicks=2),
                                     Action.make("key", keys="ctrl+s")])
    assert script.lines() == ["doubleclick 1 2", "key ctrl+s"]


class FakeExecutor:
    def __init__(self):
        self.ran = []

    def execute(self, action):
        self.ran.append(action.type)
        return "ok"


def test_run_counts_and_loops():
    executor = FakeExecutor()
    script = Script(name="t", steps=[Action.make("click", x=1, y=1)], loop=3)
    result = run(script, executor)
    assert result["executed"] == 3
    assert executor.ran == ["click", "click", "click"]


def test_run_stops_on_request():
    executor = FakeExecutor()
    script = Script(name="t", steps=[Action.make("wait", seconds=0.01)] * 5)
    result = run(script, executor, should_stop=lambda: len(executor.ran) >= 2)
    assert result["stopped"] is True
