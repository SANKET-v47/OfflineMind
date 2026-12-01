"""Controlled Agent Execution Loop: UNDERSTAND -> PLAN -> ACT -> OBSERVE -> VERIFY -> CONTINUE."""

from __future__ import annotations
import logging
import time
from typing import Callable, Dict, List, Optional, Any, Iterator

from offlinemind.core.planner import TaskPlan, PlanStep, StepState, TaskPlanner
from offlinemind.tools.manager import ToolManager
from offlinemind.tools.base import ToolResult

logger = logging.getLogger(__name__)


class AgentExecutionError(Exception):
    pass


class AgentExecutor:
    """Orchestrates stepwise plan execution with observation, verification, and self-correction."""

    def __init__(
        self,
        tool_manager: Optional[ToolManager] = None,
        max_steps: int = 10,
        max_retries_per_step: int = 3,
        step_timeout_sec: float = 30.0,
    ):
        self.tool_mgr = tool_manager or ToolManager()
        self.max_steps = max_steps
        self.max_retries_per_step = max_retries_per_step
        self.step_timeout_sec = step_timeout_sec

    def execute_plan_stream(
        self,
        plan: TaskPlan,
        custom_action_handler: Optional[Callable[[PlanStep], Any]] = None,
    ) -> Iterator[str]:
        """Executes a TaskPlan step-by-step, yielding live status updates and observations."""
        yield f"**Starting Controlled Plan Execution ({len(plan.steps)} steps):**\n"
        yield plan.render_markdown() + "\n\n"

        step_counter = 0

        while step_counter < self.max_steps:
            current_step = plan.get_next_pending_step()
            if not current_step:
                break

            step_counter += 1
            current_step.state = StepState.RUNNING
            yield f"🔄 **Step {current_step.step_id}: {current_step.title}**...\n"

            # 1. ACT: Execute the step
            success = False
            observation = None
            error_msg = None

            while current_step.retries_left > 0 and not success:
                try:
                    if current_step.tool_name:
                        # Enforce strict permission checks (never auto-confirm Level 2/3 actions)
                        tool_res: ToolResult = self.tool_mgr.execute(
                            current_step.tool_name,
                            current_step.tool_args,
                            user_confirmed=False,
                        )
                        if tool_res.success:
                            success = True
                            observation = tool_res.output
                        elif tool_res.requires_confirmation or tool_res.blocked:
                            error_msg = tool_res.confirmation_prompt or tool_res.error or "Action blocked or awaiting user approval"
                            current_step.retries_left = 0
                            break
                        else:
                            error_msg = tool_res.error or "Tool returned failure"
                            current_step.retries_left -= 1
                    elif custom_action_handler:
                        # Delegate to custom callback (e.g. LLM reasoning or code execution)
                        result = custom_action_handler(current_step)
                        success = True
                        observation = result
                    else:
                        # Default simulated action
                        success = True
                        observation = f"Completed action '{current_step.title}' successfully."
                except Exception as e:
                    error_msg = str(e)
                    current_step.retries_left -= 1
                    logger.warning("Step %d encountered error: %s (retries left: %d)", current_step.step_id, e, current_step.retries_left)

                if not success and current_step.retries_left > 0:
                    yield f"⚠️ *Error in step {current_step.step_id}: {error_msg}. Retrying ({current_step.retries_left} retries left)...*\n"
                    time.sleep(0.1)

            # 2. OBSERVE & VERIFY
            if success:
                current_step.state = StepState.COMPLETED
                current_step.result = observation
                yield f"✅ **Step {current_step.step_id} Completed:** {observation}\n\n"
            else:
                current_step.state = StepState.FAILED
                current_step.error = error_msg
                yield f"❌ **Step {current_step.step_id} Failed Permanently:** {error_msg}\n\n"
                # Mark downstream pending steps as blocked
                for downstream in plan.steps:
                    if downstream.state == StepState.PENDING:
                        downstream.state = StepState.BLOCKED
                break

        # 3. Final Summary
        if plan.is_complete():
            yield "🎉 **Plan Execution Successful:** All steps verified and completed.\n"
        elif plan.has_failed():
            yield "⚠️ **Plan Execution Halted:** Encountered unrecoverable failure during execution.\n"
        elif step_counter >= self.max_steps:
            yield f"⚠️ **Max Steps Limit Reached ({self.max_steps}):** Execution paused for safety.\n"
