"""Multi-step Task Planner with discrete step states and dependencies."""

from __future__ import annotations
from dataclasses import dataclass, field
import enum
import logging
from typing import Dict, List, Optional, Any

logger = logging.getLogger(__name__)


class StepState(enum.Enum):
    PENDING = "pending"
    RUNNING = "running"
    COMPLETED = "completed"
    FAILED = "failed"
    BLOCKED = "blocked"


@dataclass
class PlanStep:
    step_id: int
    title: str
    description: str
    action_type: str = "generic" # 'tool', 'code', 'analysis', 'file', 'verification'
    tool_name: Optional[str] = None
    tool_args: Dict[str, Any] = field(default_factory=dict)
    state: StepState = StepState.PENDING
    result: Optional[Any] = None
    error: Optional[str] = None
    retries_left: int = 3

    def to_dict(self) -> Dict[str, Any]:
        return {
            "step_id": self.step_id,
            "title": self.title,
            "description": self.description,
            "action_type": self.action_type,
            "state": self.state.value,
            "result": str(self.result) if self.result is not None else None,
            "error": self.error,
        }


class TaskPlan:
    """Represents a coherent sequence of steps to accomplish a complex goal."""

    def __init__(self, goal: str, steps: Optional[List[PlanStep]] = None):
        self.goal = goal
        self.steps: List[PlanStep] = steps or []

    def add_step(self, title: str, description: str, action_type: str = "generic", tool_name: Optional[str] = None, tool_args: Optional[Dict[str, Any]] = None) -> PlanStep:
        step_id = len(self.steps) + 1
        step = PlanStep(
            step_id=step_id,
            title=title,
            description=description,
            action_type=action_type,
            tool_name=tool_name,
            tool_args=tool_args or {},
        )
        self.steps.append(step)
        return step

    def get_next_pending_step(self) -> Optional[PlanStep]:
        for step in self.steps:
            if step.state == StepState.PENDING:
                return step
        return None

    def is_complete(self) -> bool:
        return all(s.state == StepState.COMPLETED for s in self.steps)

    def has_failed(self) -> bool:
        return any(s.state == StepState.FAILED for s in self.steps)

    def render_markdown(self) -> str:
        icons = {
            StepState.PENDING: "⏳",
            StepState.RUNNING: "🔄",
            StepState.COMPLETED: "✅",
            StepState.FAILED: "❌",
            StepState.BLOCKED: "🚫",
        }
        lines = [f"### Execution Plan: {self.goal}\n"]
        for s in self.steps:
            lines.append(f"{s.step_id}. {icons.get(s.state, '•')} **{s.title}** ({s.state.value}) - {s.description}")
        return "\n".join(lines)


class TaskPlanner:
    """Generates structured plans based on user goal."""

    @classmethod
    def create_plan_for_goal(cls, goal: str) -> TaskPlan:
        """Decomposes a user goal into an executable multi-step plan."""
        plan = TaskPlan(goal=goal)
        lower_g = goal.lower()

        # CSV Data analysis workflow (from user prompt)
        if "csv" in lower_g or ("data" in lower_g and ("graph" in lower_g or "chart" in lower_g or "analyze" in lower_g)):
            plan.add_step("Find CSV", "Locate the target CSV dataset in the local workspace", action_type="file")
            plan.add_step("Inspect CSV", "Examine schema, header columns, and row counts", action_type="file")
            plan.add_step("Validate data", "Verify data types, null counts, and integrity", action_type="analysis")
            plan.add_step("Analyze data", "Calculate statistical summaries, aggregations, and metrics", action_type="analysis")
            plan.add_step("Generate graphs", "Generate data visualization code and render charts", action_type="code")
            plan.add_step("Save results", "Persist summary metrics and visualization artifacts to disk", action_type="file")
            plan.add_step("Test", "Execute validation test script on saved output", action_type="code")
            plan.add_step("Verify", "Verify accuracy, consistency, and completeness of results", action_type="verification")
            plan.add_step("Report", "Compile and present final summary report to the user", action_type="verification")
            return plan

        # General program creation and debugging workflow
        if "program" in lower_g or "script" in lower_g or "application" in lower_g:
            plan.add_step("Define Architecture", "Specify core components, inputs, outputs, and dependencies", action_type="analysis")
            plan.add_step("Generate Code", "Write modular implementation adhering to specifications", action_type="code")
            plan.add_step("Run Code", "Execute implementation in local Python runtime", action_type="tool")
            plan.add_step("Test & Verify", "Inspect return codes and assert functional correctness", action_type="verification")
            plan.add_step("Self-Correct", "Diagnose and fix any runtime exceptions or errors", action_type="code")
            plan.add_step("Final Report", "Summarize completed program and provide execution instructions", action_type="verification")
            return plan

        # Default multi-step plan
        plan.add_step("Understand Requirements", f"Parse user objective: '{goal}'", action_type="analysis")
        plan.add_step("Gather Context", "Retrieve relevant local knowledge, memory, or documents", action_type="analysis")
        plan.add_step("Execute Action", "Perform required computation or synthesize answer", action_type="generic")
        plan.add_step("Verify Response", "Verify factual grounding and absence of unsupported claims", action_type="verification")
        return plan
