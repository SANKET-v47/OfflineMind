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


def test_agent_executor_safe_tool_runs_without_approval(tmp_path):
    tm = ToolManager(audit_log_path=tmp_path / "audit.jsonl")
    plan = TaskPlan(goal="Safe math")
    plan.add_step("Compute", "Multiply numbers", action_type="tool", tool_name="calculator", tool_args={"expression": "15 * 4"})

    executor = AgentExecutor(tool_manager=tm)
    out = "".join(executor.execute_plan_stream(plan))
    assert "60" in out
    assert plan.is_complete() is True


def test_agent_executor_dangerous_delete_requires_confirmation(tmp_path):
    target = tmp_path / "important.txt"
    target.write_text("keep", encoding="utf-8")

    # 1. Missing callback -> rejected, file intact
    tm1 = ToolManager(audit_log_path=tmp_path / "audit1.jsonl")
    plan1 = TaskPlan(goal="Delete without handler")
    plan1.add_step("Delete", "Delete file", action_type="tool", tool_name="delete_file", tool_args={"path": str(target)})
    out1 = "".join(AgentExecutor(tool_manager=tm1).execute_plan_stream(plan1, confirmation_callback=None))
    assert "Failed Permanently" in out1
    assert target.exists()

    # 2. User rejects -> rejected, file intact
    tm2 = ToolManager(audit_log_path=tmp_path / "audit2.jsonl")
    plan2 = TaskPlan(goal="Reject delete")
    plan2.add_step("Delete", "Delete file", action_type="tool", tool_name="delete_file", tool_args={"path": str(target)})
    out2 = "".join(AgentExecutor(tool_manager=tm2).execute_plan_stream(plan2, confirmation_callback=lambda _s, _p: False))
    assert "rejected by user" in out2.lower()
    assert target.exists()

    # 3. Callback raises exception -> blocked safely
    tm3 = ToolManager(audit_log_path=tmp_path / "audit3.jsonl")
    plan3 = TaskPlan(goal="Callback crash")
    plan3.add_step("Delete", "Delete file", action_type="tool", tool_name="delete_file", tool_args={"path": str(target)})

    def _boom(_s, _p):
        raise RuntimeError("dialog error")

    out3 = "".join(AgentExecutor(tool_manager=tm3).execute_plan_stream(plan3, confirmation_callback=_boom))
    assert "callback error" in out3.lower()
    assert target.exists()

    # 4. Approved -> deletes exact file using single-use token
    seen_prompts = []
    tm4 = ToolManager(audit_log_path=tmp_path / "audit4.jsonl")
    plan4 = TaskPlan(goal="Approve delete")
    plan4.add_step("Delete", "Delete file", action_type="tool", tool_name="delete_file", tool_args={"path": str(target)})

    def _approve(_s, prompt):
        seen_prompts.append(prompt)
        return True

    out4 = "".join(AgentExecutor(tool_manager=tm4).execute_plan_stream(plan4, confirmation_callback=_approve))
    assert plan4.is_complete() is True
    assert not target.exists()
    assert len(seen_prompts) == 1
    assert str(target.resolve()) in seen_prompts[0]


def test_agent_executor_expired_invalid_reused_and_mismatched_tokens(tmp_path):
    import time

    # 1. Expired token during confirmation delay
    f1 = tmp_path / "exp.txt"
    f1.write_text("data", encoding="utf-8")
    tm_exp = ToolManager(audit_log_path=tmp_path / "audit_exp.jsonl", approval_ttl_sec=0.02)
    plan_exp = TaskPlan(goal="Slow approval")
    plan_exp.add_step("Delete", "Delete slow", action_type="tool", tool_name="delete_file", tool_args={"path": str(f1)})

    def _slow_approve(_s, _p):
        time.sleep(0.05)
        return True

    out_exp = "".join(AgentExecutor(tool_manager=tm_exp).execute_plan_stream(plan_exp, confirmation_callback=_slow_approve))
    assert "expired" in out_exp.lower()
    assert f1.exists()

    # 2. Argument mutation during callback -> mismatched token rejected
    f2 = tmp_path / "orig.txt"
    f3 = tmp_path / "other.txt"
    f2.write_text("a", encoding="utf-8")
    f3.write_text("b", encoding="utf-8")
    tm_mis = ToolManager(audit_log_path=tmp_path / "audit_mis.jsonl")
    plan_mis = TaskPlan(goal="Mutated args")
    plan_mis.add_step("Delete", "Delete file", action_type="tool", tool_name="delete_file", tool_args={"path": str(f2)})

    def _tamper(step, _p):
        step.tool_args["path"] = str(f3)
        return True

    out_mis = "".join(AgentExecutor(tool_manager=tm_mis).execute_plan_stream(plan_mis, confirmation_callback=_tamper))
    assert "changed after approval" in out_mis.lower()
    assert f2.exists() and f3.exists()

    # 3. Direct invalid & reused token via executor's strict ToolManager
    tm_strict = ToolManager(audit_log_path=tmp_path / "audit_strict.jsonl")
    assert tm_strict.strict_tokens is True
    bad_res = tm_strict.execute("delete_file", {"path": str(f2)}, approval_token="nonexistent-token")
    assert bad_res.success is False
    tok = tm_strict.execute("delete_file", {"path": str(f2)}).approval_token
    assert tm_strict.execute("delete_file", {"path": str(f2)}, approval_token=tok).success is True
    assert not f2.exists()
    reused = tm_strict.execute("delete_file", {"path": str(f3)}, approval_token=tok)
    assert reused.success is False
    assert f3.exists()


def test_agent_executor_no_simulated_success_without_handler(tmp_path):
    tm = ToolManager(audit_log_path=tmp_path / "audit_nosim.jsonl")
    plan = TaskPlan(goal="Unsatisfied step")
    plan.add_step("Think", "Unwired generic step", action_type="generic")
    executor = AgentExecutor(tool_manager=tm, max_retries_per_step=1)
    out = "".join(executor.execute_plan_stream(plan))
    assert "Completed action" not in out
    assert plan.steps[0].state == StepState.FAILED


def test_planner_rejects_empty_and_invalid_goals():
    for bad_goal in ("", "   ", "?!", "ab"):
        assert TaskPlanner.validate_goal(bad_goal) is not None
        with pytest.raises(ValueError):
            TaskPlanner.create_plan_for_goal(bad_goal)

    empty_plan = TaskPlan(goal="Empty")
    out = "".join(AgentExecutor().execute_plan_stream(empty_plan))
    assert "Plan Validation Error" in out
    assert "Successful" not in out


def test_task_planner_learning_cpp_7_day_and_other_categories():
    from offlinemind.core.planner import PlanCategory

    cpp_goal = "Create a plan to learn C++ programming in 7 days."
    assert TaskPlanner.classify_goal(cpp_goal) == PlanCategory.LEARNING
    cpp_plan = TaskPlanner.create_plan_for_goal(cpp_goal)

    assert cpp_plan.category == PlanCategory.LEARNING
    assert cpp_plan.is_executable is False
    assert len(cpp_plan.steps) == 7
    titles = [s.title for s in cpp_plan.steps]
    assert titles[0].startswith("Day 1:")
    assert titles[-1].startswith("Day 7:")
    combined = " ".join(f"{s.title} {s.description}" for s in cpp_plan.steps).lower()
    assert "c++" in combined
    assert "stl" in combined
    assert "define architecture" not in combined

    # Learning plans must NOT execute via AgentExecutor or mark study days completed
    exec_out = "".join(AgentExecutor().execute_plan_stream(cpp_plan))
    assert "not executable" in exec_out.lower() or "advisory" in exec_out.lower()
    assert all(s.state == StepState.PENDING for s in cpp_plan.steps)

    # 5-day Python study plan
    py_goal = "Create a 5-day study plan for Python"
    assert TaskPlanner.classify_goal(py_goal) == PlanCategory.LEARNING
    py_plan = TaskPlanner.create_plan_for_goal(py_goal)
    assert py_plan.is_executable is False
    assert len(py_plan.steps) == 5
    assert all("python" in f"{s.title} {s.description}".lower() for s in py_plan.steps)

    # Software development goal remains executable
    dev_goal = "Build a Python script to organize notes"
    assert TaskPlanner.classify_goal(dev_goal) == PlanCategory.SOFTWARE_DEV
    dev_plan = TaskPlanner.create_plan_for_goal(dev_goal)
    assert dev_plan.is_executable is True
    assert any(s.title == "Define Architecture" for s in dev_plan.steps)

    # Research goal classification
    res_goal = "Research and compare local RAG chunking strategies"
    assert TaskPlanner.classify_goal(res_goal) == PlanCategory.RESEARCH
    res_plan = TaskPlanner.create_plan_for_goal(res_goal)
    assert res_plan.category == PlanCategory.RESEARCH
    assert len(res_plan.steps) >= 4


def test_agent_executor_sets_rejected_step_state_on_denial(tmp_path):
    target = tmp_path / "keep_me.txt"
    target.write_text("safe", encoding="utf-8")
    tm = ToolManager(audit_log_path=tmp_path / "audit_rej.jsonl")
    plan = TaskPlan(goal="Attempt file deletion")
    plan.add_step("Delete step", "Try deleting", action_type="tool", tool_name="delete_file", tool_args={"path": str(target)})
    plan.add_step("Followup", "Blocked step", action_type="generic")

    out = "".join(AgentExecutor(tool_manager=tm).execute_plan_stream(plan, confirmation_callback=lambda _s, _p: False))
    assert "rejected by user" in out.lower()
    assert plan.steps[0].state == StepState.REJECTED
    assert plan.steps[1].state == StepState.BLOCKED
    assert target.exists()


def test_agent_executor_forces_strict_tokens_and_step_timeout(tmp_path):
    import time

    permissive_tm = ToolManager(audit_log_path=tmp_path / "audit_timeout.jsonl", strict_tokens=False)
    executor = AgentExecutor(tool_manager=permissive_tm, max_retries_per_step=5, step_timeout_sec=0.02)
    assert executor.tool_mgr.strict_tokens is True

    plan = TaskPlan(goal="Timeout guard test")
    plan.add_step("Slow step", "Simulates slow failing step", action_type="analysis")
    plan.add_step("Next step", "Must stay blocked", action_type="generic")

    def _slow_fail(_step):
        time.sleep(0.03)
        raise RuntimeError("transient error")

    out = "".join(executor.execute_plan_stream(plan, custom_action_handler=_slow_fail))
    assert "timed out" in out.lower() or "failed permanently" in out.lower()
    assert plan.steps[0].state == StepState.FAILED
    assert plan.steps[1].state == StepState.BLOCKED


def test_agent_executor_uses_init_confirmation_callback(tmp_path):
    target = tmp_path / "init_cb_delete.txt"
    target.write_text("sensitive", encoding="utf-8")

    tm = ToolManager(audit_log_path=tmp_path / "audit_init_cb.jsonl")
    seen = []

    def _init_reject(_step, prompt):
        seen.append(prompt)
        return False

    executor = AgentExecutor(tool_manager=tm, confirmation_callback=_init_reject)
    plan = TaskPlan(goal="Init callback enforcement")
    plan.add_step("Delete", "Delete file", action_type="tool", tool_name="delete_file", tool_args={"path": str(target)})

    out = "".join(executor.execute_plan_stream(plan))
    assert len(seen) == 1
    assert "rejected by user" in out.lower()
    assert target.exists()
