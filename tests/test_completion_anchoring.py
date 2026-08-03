"""Completion must be anchored to real successful writes, not LLM self-report."""

from __future__ import annotations

from dreamcycle.config import DreamCycleConfig
from dreamcycle.react.engine import ReActEngine
from dreamcycle.react.planner import TaskPlan, Task, TaskPriority, TaskStatus
from dreamcycle.tools.base import Tool, ToolRegistry, ToolResult


class _StubWriteTool(Tool):
    """Stand-in for viking_remember whose success is scripted per call."""

    def __init__(self, outcomes: list[bool]) -> None:
        self._outcomes = outcomes
        self.calls = 0

    @property
    def name(self) -> str:
        return "viking_remember"

    @property
    def description(self) -> str:
        return "stub write tool"

    @property
    def parameters_schema(self) -> dict:
        return {"type": "object", "properties": {}}

    def execute(self, **kwargs) -> ToolResult:
        ok = self._outcomes[min(self.calls, len(self._outcomes) - 1)]
        self.calls += 1
        return ToolResult(success=ok, output="OK" if ok else "DENIED: duplicate")


def _config(tmp_path) -> DreamCycleConfig:
    import os

    os.environ["DREAMCYCLE_DATA_DIR"] = str(tmp_path)
    os.environ["DREAMCYCLE_LLM_API_KEY"] = "test-key"
    return DreamCycleConfig()


def _plan() -> TaskPlan:
    return TaskPlan(
        job_name="deduplication",
        tasks=[Task(id="dd-1", description="merge duplicates", priority=TaskPriority.HIGH)],
    )


def _tool_call_message():
    return {
        "role": "assistant",
        "content": None,
        "tool_calls": [
            {"id": "c1", "function": {"name": "viking_remember", "arguments": "{}"}}
        ],
    }


def _text_message(text: str):
    return {"role": "assistant", "content": text}


def test_plan_complete_without_writes_is_pushed_back(tmp_path, monkeypatch) -> None:
    """Declaring completion with zero successful writes must be challenged once."""
    registry = ToolRegistry()
    registry.register(_StubWriteTool([True]))
    engine = ReActEngine(_config(tmp_path), registry, "system")

    # 1st turn: bare completion claim (no writes yet) -> engine should nudge.
    # 2nd turn: a real successful write. 3rd turn: completion now accepted.
    scripted = [
        {"choices": [{"message": _text_message("PLAN COMPLETE: nothing to do"), "finish_reason": "stop"}]},
        {"choices": [{"message": _tool_call_message(), "finish_reason": "tool_calls"}]},
        {"choices": [{"message": _text_message("PLAN COMPLETE: merged one doc"), "finish_reason": "stop"}]},
    ]
    calls = {"n": 0}

    def fake_call_llm():
        i = calls["n"]
        calls["n"] += 1
        return scripted[min(i, len(scripted) - 1)]

    monkeypatch.setattr(engine, "_call_llm", fake_call_llm)

    plan = engine.execute_plan(_plan())

    assert engine.successful_writes == 1
    # The premature completion was rejected, so the engine kept working.
    assert calls["n"] >= 3
    assert plan.is_complete


def test_all_tools_failing_trips_error_breaker(tmp_path, monkeypatch) -> None:
    """A turn whose every tool call fails counts toward the error breaker."""
    registry = ToolRegistry()
    registry.register(_StubWriteTool([False]))  # always DENIED
    engine = ReActEngine(_config(tmp_path), registry, "system")

    def fake_call_llm():
        return {"choices": [{"message": _tool_call_message(), "finish_reason": "tool_calls"}]}

    monkeypatch.setattr(engine, "_call_llm", fake_call_llm)

    plan = engine.execute_plan(_plan())

    # No successful writes, and the loop aborted via the error breaker rather
    # than burning the entire turn budget.
    assert engine.successful_writes == 0
    assert engine.turn_count <= engine._max_errors + 1
    # Unfinished task ends up skipped, not silently completed.
    assert all(t.status != TaskStatus.COMPLETED for t in plan.tasks)
