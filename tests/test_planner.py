"""Unit tests for TaskPlanner and AgentExecutor loop."""

import pytest
from offlinemind.core.planner import TaskPlanner, TaskPlan, PlanStep, StepState
from offlinemind.core.agent_loop import AgentExecutor
from offlinemind.tools.manager import ToolManager


def test_task_planner_csv_workflow():
    # User's exact prompt example:
    # "Create a Python application that reads my CSV, analyzes the data, creates graphs and saves the result."
    goal = "Create a Python application that reads my CSV, analyzes the data, creates graphs and saves the result."
    plan = TaskPlanner.create_plan_for_goal(goal)

    assert len(plan.steps) == 9
    step_titles = [s.title for s in plan.steps]
    assert "Find CSV" in step_titles
    assert "Inspect CSV" in step_titles
    assert "Validate data" in step_titles
    assert "Analyze data" in step_titles
    assert "Generate graphs" in step_titles
    assert "Save results" in step_titles
    assert "Test" in step_titles
    assert "Verify" in step_titles
    assert "Report" in step_titles


def test_agent_executor_success_loop():
    plan = TaskPlan(goal="Calculate math")
    plan.add_step("Step 1", "Compute addition", action_type="tool", tool_name="calculator", tool_args={"expression": "100 + 25"})

    executor = AgentExecutor()
    stream_output = "".join(list(executor.execute_plan_stream(plan)))

    assert "125" in stream_output
    assert plan.is_complete() is True
    assert plan.steps[0].state == StepState.COMPLETED


def test_agent_executor_failure_and_blocking():
    plan = TaskPlan(goal="Test error handling")
    plan.add_step("Step 1", "Try invalid tool", action_type="tool", tool_name="non_existent_tool")
    plan.add_step("Step 2", "Should be blocked", action_type="generic")

    executor = AgentExecutor(max_retries_per_step=1)
    stream_output = "".join(list(executor.execute_plan_stream(plan)))

    assert "Failed Permanently" in stream_output
    assert plan.steps[0].state == StepState.FAILED
    assert plan.steps[1].state == StepState.BLOCKED
