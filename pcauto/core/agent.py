"""The real-time agent loop.

One :class:`Agent` per PC.  It owns the task queue, the running goal, the
conversation transcript and the state machine that the phone mirrors.

    idle -> running -> (paused | waiting_approval) -> idle

The loop is intentionally simple and fast: grab frame, decide, act, repeat.  It
never blocks the frame stream, so the phone keeps seeing the desktop while the
model is thinking.
"""
from __future__ import annotations

import logging
import queue
import threading
import time
import uuid
from dataclasses import dataclass, field
from typing import Callable

from pcauto.core.actions import Action
from pcauto.core.capture import ScreenCapture
from pcauto.core.executor import ActionError, Executor
from pcauto.core.llm import HeuristicPlanner, LLMClient, parse_model_actions
from pcauto.core.safety import Guard

log = logging.getLogger(__name__)

IDLE, RUNNING, PAUSED, WAITING = "idle", "running", "paused", "waiting_approval"


@dataclass
class Task:
    task_id: str
    goal: str
    source: str = "prompt"          # prompt | voice | script | video
    plan: list[dict] = field(default_factory=list)
    steps: list[dict] = field(default_factory=list)
    created: float = field(default_factory=time.time)
    status: str = "pending"
    summary: str = ""
    step_index: int = 0


class Agent:
    def __init__(self, capture: ScreenCapture, executor: Executor, guard: Guard,
                 llm: LLMClient | None = None, emit: Callable[[dict], None] | None = None,
                 max_steps: int = 30, think_delay: float = 0.15) -> None:
        self.capture = capture
        self.executor = executor
        self.guard = guard
        self.llm = llm or LLMClient()
        self.emit = emit or (lambda _m: None)
        self.max_steps = max_steps
        self.think_delay = think_delay
        self.planner = HeuristicPlanner()

        self.state = IDLE
        self.current: Task | None = None
        self.history: list[dict] = []
        self.transcript: list[str] = []
        self._queue: "queue.Queue[Task]" = queue.Queue()
        self._worker: threading.Thread | None = None
        self._stop = threading.Event()
        self._pause = threading.Event()
        self._lock = threading.Lock()
        self.tasks: list[Task] = []

    # ------------------------------------------------------------------ status
    def snapshot(self) -> dict:
        task = self.current
        return {
            "state": self.state,
            "task": None if not task else {
                "task_id": task.task_id, "goal": task.goal, "source": task.source,
                "status": task.status, "step": task.step_index, "summary": task.summary,
                "plan": task.plan, "steps": task.steps,
            },
            "llm": {"enabled": self.llm.enabled, "model": self.llm.config.model if self.llm.enabled else "offline"},
            "queue": self._queue.qsize(),
        }

    def _set_state(self, state: str) -> None:
        self.state = state
        self.emit({"t": "state", "state": state})

    def log(self, text: str, level: str = "info") -> None:
        log.info("%s", text)
        self.emit({"t": "log", "level": level, "text": text})

    # -------------------------------------------------------------- task input
    def submit(self, goal: str, source: str = "prompt", steps: list[Action] | None = None) -> Task:
        goal = (goal or "").strip()
        if not goal and not steps:
            raise ValueError("empty goal")
        task = Task(task_id=uuid.uuid4().hex[:10], goal=goal or "(script)", source=source,
                    plan=[s.to_dict() for s in (steps or [])])
        self.tasks.append(task)
        self._queue.put(task)
        self.emit({"t": "task", "task_id": task.task_id, "goal": task.goal,
                   "source": task.source, "plan": task.plan, "steps": [], "status": "pending"})
        self._ensure_worker()
        return task

    def say(self, text: str) -> None:
        """Inject a spoken/typed instruction into the running conversation."""
        text = (text or "").strip()
        if not text:
            return
        self.transcript.append(text)
        self.emit({"t": "log", "level": "user", "text": f"you: {text}"})
        if self.state in {IDLE}:
            self.submit(text, source="voice")
        elif self.current:
            self.current.goal = f"{self.current.goal}\nUpdate: {text}"

    def pause(self) -> None:
        if self.state == RUNNING:
            self._pause.set()
            self.executor.paused.set()
            self._set_state(PAUSED)

    def resume(self) -> None:
        if self.state == PAUSED:
            self._pause.clear()
            self.executor.paused.clear()
            self._set_state(RUNNING)

    def stop(self) -> None:
        self._stop.set()
        self._pause.clear()
        self.executor.stop()
        if self.current:
            self.current.status = "stopped"
        self._set_state(IDLE)

    def takeover(self) -> None:
        """Human grabbed the mouse: abandon the current action stream."""
        self.log("takeover: agent paused, human has control", "warn")
        self.pause()

    # ----------------------------------------------------------------- worker
    def _ensure_worker(self) -> None:
        if self._worker and self._worker.is_alive():
            return
        self._worker = threading.Thread(target=self._work, name="pcauto-agent", daemon=True)
        self._worker.start()

    def _work(self) -> None:
        while True:
            try:
                task = self._queue.get(timeout=0.5)
            except queue.Empty:
                if self.state not in {PAUSED, WAITING}:
                    self._set_state(IDLE)
                continue
            self._stop.clear()
            self.executor.reset()
            self.current = task
            try:
                if task.plan:
                    self._run_steps(task, [Action.from_dict(item) for item in task.plan])
                else:
                    self._run_goal(task)
            except Exception as exc:  # keep the agent alive
                log.exception("task failed")
                task.status = "error"
                task.summary = str(exc)
                self.emit({"t": "error", "text": str(exc)})
                self.log(f"task failed: {exc}", "error")
            finally:
                if task.status == "pending":
                    task.status = "done"
                self.emit({"t": "task", "task_id": task.task_id, "goal": task.goal,
                           "source": task.source, "status": task.status,
                           "summary": task.summary, "plan": task.plan, "steps": task.steps})
                self.current = None
                self._set_state(IDLE)

    def _wait_if_paused(self) -> bool:
        while self._pause.is_set() and not self._stop.is_set():
            time.sleep(0.1)
        return not self._stop.is_set()

    def _record(self, task: Task, index: int, action: Action, result: str, error: str = "") -> None:
        entry = {"type": action.type, "params": action.params, "result": result, "error": error,
                 "ts": time.time()}
        task.steps.append(entry)
        task.step_index = index + 1
        self.history.append({"action": action.to_dict(), "result": result, "error": error})
        self.emit({"t": "step", "task_id": task.task_id, "index": index,
                   "action": action.to_dict(), "description": action.describe(),
                   "result": result, "error": error})

    def _run_steps(self, task: Task, actions: list[Action]) -> None:
        task.status = "running"
        self._set_state(RUNNING)
        self.log(f"running {len(actions)} step(s) from {task.source}")
        for index, action in enumerate(actions):
            if not self._wait_if_paused():
                task.status = "stopped"
                return
            try:
                result = self.executor.execute(action)
                self._record(task, index, action, result)
                if action.type == "finish":
                    task.status = "done"
                    task.summary = str(action.params.get("summary", ""))
                    return
            except ActionError as exc:
                self._record(task, index, action, "", str(exc))
                if "cancelled" in str(exc):
                    task.status = "stopped"
                    return
                if "denied" in str(exc) or "blocked" in str(exc):
                    task.status = "aborted"
                    return
            except Exception as exc:
                self._record(task, index, action, "", str(exc))
                self.log(f"step {index + 1} failed: {exc}", "error")
        task.status = "done" if task.status == "running" else task.status

    def _run_goal(self, task: Task) -> None:
        task.status = "running"
        self._set_state(RUNNING)
        self.log(f"goal: {task.goal}")

        if not self.llm.enabled:
            plan = self.planner.plan(task.goal)
            task.plan = [a.to_dict() for a in plan]
            self.log("offline planner: " + ", ".join(a.describe() for a in plan))
            self._run_steps(task, plan)
            return

        consecutive_failures = 0
        for step in range(self.max_steps):
            if not self._wait_if_paused():
                task.status = "stopped"
                return
            try:
                image = self.capture.grab()
            except Exception as exc:
                raise RuntimeError(f"cannot capture screen: {exc}") from exc

            try:
                reply = self.llm.decide(image, task.goal, self.history, self.transcript,
                                        image.size)
            except Exception as exc:
                self.log(f"model error: {exc}", "error")
                task.status = "error"
                task.summary = str(exc)
                return

            actions, thought, done = parse_model_actions(reply)
            if thought:
                self.log(f"thinking: {thought}", "debug")
            if not actions:
                consecutive_failures += 1
                self.log("model returned no actions", "warn")
                if consecutive_failures >= 2 or done:
                    task.status = "done"
                    task.summary = thought or "no further actions"
                    return
                time.sleep(0.6)
                continue
            consecutive_failures = 0

            for index, action in enumerate(actions):
                try:
                    result = self.executor.execute(action)
                    self._record(task, step * 10 + index, action, result)
                    if action.type == "finish":
                        task.status = "done"
                        task.summary = str(action.params.get("summary", thought))
                        return
                except ActionError as exc:
                    self._record(task, step * 10 + index, action, "", str(exc))
                    if any(word in str(exc) for word in ("cancelled", "denied", "blocked")):
                        task.status = "stopped" if "cancelled" in str(exc) else "aborted"
                        return
            if done:
                task.status = "done"
                task.summary = thought
                return
            time.sleep(self.think_delay)
        task.status = "done"
        task.summary = f"reached step limit ({self.max_steps})"

    # ------------------------------------------------------------ convenience
    def run_blocking(self, goal: str, source: str = "prompt") -> Task:
        task = self.submit(goal, source)
        while self.current is not task and not self._queue.empty():
            time.sleep(0.05)
        while task.status == "pending":
            time.sleep(0.1)
        return task
