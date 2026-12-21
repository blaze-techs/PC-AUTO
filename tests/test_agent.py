import time

import pytest

from pcauto.core.actions import Action
from pcauto.core.llm import HeuristicPlanner


def wait_for(predicate, timeout=8.0, interval=0.05):
    deadline = time.time() + timeout
    while time.time() < deadline:
        if predicate():
            return True
        time.sleep(interval)
    return False


def test_offline_planner_runs_task(runtime):
    task = runtime.agent.submit("open notepad and type Hello World", source="prompt")
    assert wait_for(lambda: task.status in {"done", "error", "aborted"})
    assert task.status == "done"
    types = [step["type"] for step in task.steps]
    assert types[0] == "open"
    assert "type" in types
    backend_calls = [call[0] for call in runtime.backend.calls]
    assert "open" in backend_calls


def test_script_task_executes_steps(runtime):
    task = runtime.agent.submit("demo", source="script",
                                steps=[Action.make("click", x=10, y=20),
                                       Action.make("type", text="hi")])
    assert wait_for(lambda: task.status in {"done", "error"})
    assert task.status == "done"
    assert len(task.steps) == 2


def test_blocked_action_aborts_task(runtime):
    task = runtime.agent.submit("danger", source="script",
                                steps=[Action.make("shell", command="rm -rf /")])
    assert wait_for(lambda: task.status in {"done", "error", "aborted"})
    assert task.status == "aborted"
    assert "blocked" in task.steps[0]["error"]


def test_pause_and_stop(runtime):
    runtime.agent.submit("demo", source="script",
                         steps=[Action.make("wait", seconds=0.3)] * 6)
    assert wait_for(lambda: runtime.agent.state == "running")
    runtime.agent.pause()
    assert runtime.agent.state == "paused"
    runtime.agent.resume()
    assert runtime.agent.state == "running"
    runtime.agent.stop()
    assert wait_for(lambda: runtime.agent.state == "idle")


def test_voice_input_is_queued(runtime):
    runtime.agent.say("open calculator")
    assert wait_for(lambda: runtime.agent.current is not None or runtime.agent.tasks)
    assert runtime.agent.tasks
    assert "calculator" in runtime.agent.tasks[0].goal


def test_heuristic_planner_splits_compound_commands():
    plan = HeuristicPlanner().plan("open notepad and type Hello World")
    assert [a.type for a in plan] == ["open", "type"]
    assert plan[1].params["text"] == "Hello World"
