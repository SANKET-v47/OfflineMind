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
        confirmation_callback: Optional[Callable[[PlanStep, str], bool]] = None,
    ):
        self.tool_mgr = tool_manager or ToolManager(strict_tokens=True)
        if hasattr(self.tool_mgr, "strict_tokens") and not self.tool_mgr.strict_tokens:
            self.tool_mgr.strict_tokens = True
        self.max_steps = max_steps
        self.max_retries_per_step = max_retries_per_step
        self.step_timeout_sec = step_timeout_sec
        self.confirmation_callback = confirmation_callback

    def execute_plan_stream(
        self,
        plan: TaskPlan,
        custom_action_handler: Optional[Callable[[PlanStep], Any]] = None,
        confirmation_callback: Optional[Callable[[PlanStep, str], bool]] = None,
    ) -> Iterator[str]:
        """Executes a TaskPlan step-by-step, yielding live status updates and observations."""
        if not plan.steps:
            yield "⚠️ **Plan Validation Error:** Cannot execute an empty plan with zero steps.\n"
            return

        if not getattr(plan, "is_executable", True):
            yield plan.render_markdown() + "\n\n"
            yield "ℹ️ **Advisory / Study Plan:** Automated computer-tool execution is disabled for learning and advisory plans. Follow the study steps above directly.\n"
            return

        yield f"**Starting Controlled Plan Execution ({len(plan.steps)} steps):**\n"
        yield plan.render_markdown() + "\n\n"

        active_cb = confirmation_callback if confirmation_callback is not None else self.confirmation_callback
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
            rejected_by_user = False
            observation = None
            error_msg = None
            step_start = time.monotonic()

            while current_step.retries_left > 0 and not success:
                if (time.monotonic() - step_start) > self.step_timeout_sec:
                    error_msg = f"Step timed out after {self.step_timeout_sec:.1f}s."
                    break
                try:
                    if current_step.tool_name:
                        # First attempt without prior approval (enforces strict_tokens=True)
                        tool_res: ToolResult = self.tool_mgr.execute(
                            current_step.tool_name,
                            current_step.tool_args,
                            user_confirmed=False,
                        )
                        if tool_res.requires_confirmation:
                            prompt = tool_res.confirmation_prompt or (
                                f"Confirm execution of '{current_step.tool_name}' for step '{current_step.title}'."
                            )
                            token = tool_res.approval_token
                            if not token:
                                error_msg = tool_res.error or "Missing single-use approval token."
                                break
                            if active_cb is None:
                                self.tool_mgr.reject_approval(token, reason="No confirmation callback provided")
                                error_msg = f"Approval required ({prompt}), but no confirmation callback is available."
                                break
                            try:
                                approved = bool(active_cb(current_step, prompt))
                            except Exception as cb_err:
                                self.tool_mgr.reject_approval(token, reason=f"Confirmation callback failed: {cb_err}")
                                error_msg = f"Confirmation callback error: {cb_err}"
                                break
                            if not approved:
                                self.tool_mgr.reject_approval(token, reason="User rejected confirmation")
                                rejected_by_user = True
                                error_msg = f"Operation rejected by user: {prompt}"
                                break

                            # Execute exact same tool & arguments using single-use approval token
                            tool_res = self.tool_mgr.execute(
                                current_step.tool_name,
                                current_step.tool_args,
                                approval_token=token,
                            )
                            if tool_res.success:
                                success = True
                                observation = tool_res.output
                            else:
                                error_msg = tool_res.error or "Approved tool execution failed."
                                break
                        elif tool_res.success:
                            success = True
                            observation = tool_res.output
                        else:
                            error_msg = tool_res.error or "Tool returned failure"
                            current_step.retries_left -= 1
                    elif custom_action_handler:
                        # Delegate to custom callback (e.g. RAG/Knowledge/LLM step handler)
                        result = custom_action_handler(current_step)
                        success = True
                        observation = result
                    else:
                        error_msg = f"No tool or execution handler configured for step '{current_step.title}'."
                        break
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
            elif rejected_by_user:
                current_step.state = StepState.REJECTED
                current_step.error = error_msg
                yield f"⛔ **Step {current_step.step_id} Rejected:** {error_msg}\n\n"
                for downstream in plan.steps:
                    if downstream.state == StepState.PENDING:
                        downstream.state = StepState.BLOCKED
                break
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
