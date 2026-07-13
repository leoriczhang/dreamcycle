"""ReAct Engine — the core reasoning loop.

Implements: Observe → Think → Act → Reflect
with automatic error recovery and turn budgeting.
"""

from __future__ import annotations

import json
import logging
import time
from typing import Any, Callable, Dict, List, Optional

import httpx
from openai import OpenAI
from ..config import DreamCycleConfig
from ..tools.base import ToolRegistry, ToolResult
from .memory import WorkingMemory
from .planner import Task, TaskPlan, TaskStatus

logger = logging.getLogger(__name__)


class ReActEngine:
    """ReAct reasoning engine that drives tool-using agents.
    
    The engine maintains a conversation with the LLM, presenting it with:
    - A system prompt describing the current job
    - The task plan and current progress
    - Working memory summary
    - Tool results
    
    On each turn it:
    1. Sends context to LLM
    2. If LLM returns tool_calls → execute tools (ACT)
    3. If LLM returns text → parse as THINK/REFLECT
    4. Check termination conditions
    """

    def __init__(
        self,
        config: DreamCycleConfig,
        tools: ToolRegistry,
        system_prompt: str,
    ):
        self._config = config
        self._tools = tools
        self._system_prompt = system_prompt
        self._memory = WorkingMemory()
        self._messages: List[Dict[str, Any]] = []
        self._client = OpenAI(
            api_key=config.llm.api_key,
            base_url=config.llm.base_url.rstrip("/"),
            timeout=httpx.Timeout(120.0, connect=30.0),
        )
        self._turn_count = 0
        self._consecutive_errors = 0
        self._max_turns = config.scheduler.max_turns_per_job
        self._max_errors = config.scheduler.max_consecutive_errors

    def execute_plan(self, plan: TaskPlan, on_step: Optional[Callable] = None) -> TaskPlan:
        """Execute a full task plan using the ReAct loop.
        
        Args:
            plan: The task plan to execute
            on_step: Optional callback for each step (for logging)
            
        Returns:
            The updated TaskPlan with results
        """
        logger.info("[ReAct] Starting plan: %s (%d tasks)", plan.job_name, len(plan.tasks))
        self._memory.reset()
        self._messages = [{"role": "system", "content": self._system_prompt}]
        self._turn_count = 0
        self._consecutive_errors = 0

        # Initial user message with the plan
        plan_desc = self._format_plan(plan)
        self._messages.append({
            "role": "user",
            "content": (
                f"Execute the following maintenance plan:\n\n{plan_desc}\n\n"
                "Work through each task in order. Use tools to gather information and make changes. "
                "After completing each task, state which task you've finished and what was done. "
                "When all tasks are complete, write a final summary starting with 'PLAN COMPLETE:'."
            ),
        })

        while self._turn_count < self._max_turns:
            if self._consecutive_errors >= self._max_errors:
                logger.warning("[ReAct] Too many consecutive errors (%d), aborting", self._consecutive_errors)
                break

            if plan.is_complete:
                logger.info("[ReAct] All tasks complete")
                break

            # Call LLM
            response = self._call_llm()
            if response is None:
                self._consecutive_errors += 1
                time.sleep(2)
                continue

            choice = response.get("choices", [{}])[0]
            message = choice.get("message", {})
            finish_reason = choice.get("finish_reason", "")

            self._messages.append(message)
            self._turn_count += 1

            # Handle tool calls (ACT phase)
            tool_calls = message.get("tool_calls")
            if tool_calls:
                self._consecutive_errors = 0
                for tc in tool_calls:
                    func = tc.get("function", {})
                    name = func.get("name", "")
                    try:
                        args = json.loads(func.get("arguments", "{}"))
                    except json.JSONDecodeError:
                        args = {}

                    logger.debug("[ReAct] ACT: %s(%s)", name, json.dumps(args, ensure_ascii=False)[:80])
                    result = self._tools.execute(name, **args)

                    # Record in working memory
                    self._memory.act(name, args, result.output[:500], result.success)
                    if on_step:
                        on_step("act", name, args, result)

                    # Send tool result back
                    self._messages.append({
                        "role": "tool",
                        "tool_call_id": tc.get("id", ""),
                        "content": result.truncated(3000),
                    })

            # Handle text response (THINK/REFLECT phase)
            elif message.get("content"):
                content = message["content"]
                self._consecutive_errors = 0

                # Check for plan completion signal
                if "PLAN COMPLETE:" in content:
                    self._memory.reflect(content)
                    self._mark_remaining_complete(plan, content)
                    if on_step:
                        on_step("reflect", "plan_complete", {}, None)
                    break

                # Check for task completion markers
                self._check_task_completion(plan, content)
                self._memory.think(content)
                if on_step:
                    on_step("think", content[:100], {}, None)

            # Check if LLM is done
            if finish_reason == "stop" and not tool_calls:
                content = message.get("content", "")
                if "PLAN COMPLETE:" in content or plan.is_complete:
                    break
                # LLM stopped but plan isn't done — nudge it
                self._messages.append({
                    "role": "user",
                    "content": (
                        f"Progress: {plan.progress:.0%} complete. "
                        f"Remaining tasks: {[t.description for t in plan.pending_tasks][:3]}. "
                        "Continue working on the next task."
                    ),
                })

        # Mark any still-pending tasks as skipped
        for task in plan.pending_tasks:
            task.status = TaskStatus.SKIPPED
            task.result = "Skipped: turn budget exhausted"

        logger.info(
            "[ReAct] Plan %s finished: %d completed, %d failed, %d skipped (%d turns)",
            plan.job_name,
            len(plan.completed_tasks),
            len(plan.failed_tasks),
            len([t for t in plan.tasks if t.status == TaskStatus.SKIPPED]),
            self._turn_count,
        )
        return plan

    def _call_llm(self) -> Optional[Dict]:
        """Call the LLM with retry logic."""
        try:
            resp = self._client.chat.completions.create(
                model=self._config.llm.model,
                messages=self._messages,
                tools=self._tools.all_schemas(),
                temperature=self._config.llm.temperature,
                max_tokens=self._config.llm.max_tokens,
            )
            return resp.model_dump()
        except Exception as e:
            logger.error("[ReAct] LLM call failed: %s", e)
            return None

    def _format_plan(self, plan: TaskPlan) -> str:
        """Format the plan for the LLM."""
        lines = [f"## Plan: {plan.job_name}\n"]
        for i, task in enumerate(plan.tasks, 1):
            status_icon = {"pending": "⬜", "in_progress": "🔄", "completed": "✅", "failed": "❌", "skipped": "⏭️"}
            icon = status_icon.get(task.status.value, "⬜")
            lines.append(f"{icon} {i}. [{task.priority.value}] {task.description}")
        return "\n".join(lines)

    def _check_task_completion(self, plan: TaskPlan, content: str) -> None:
        """Check if the LLM's response indicates task completion."""
        content_lower = content.lower()
        for task in plan.tasks:
            if task.status != TaskStatus.PENDING:
                continue
            # Check if the LLM mentions completing this task
            task_keywords = task.description.lower().split()[:4]
            if any(kw in content_lower for kw in ["completed", "done", "finished", "完成"]):
                if any(kw in content_lower for kw in task_keywords):
                    task.status = TaskStatus.COMPLETED
                    task.result = content[:200]
                    logger.info("[ReAct] Task %s marked complete: %s", task.id, task.description[:50])

    def _mark_remaining_complete(self, plan: TaskPlan, summary: str) -> None:
        """Mark remaining pending tasks based on the final summary."""
        for task in plan.pending_tasks:
            task.status = TaskStatus.COMPLETED
            task.result = "Completed in batch (per final summary)"

    @property
    def working_memory(self) -> WorkingMemory:
        return self._memory

    @property
    def turn_count(self) -> int:
        return self._turn_count
