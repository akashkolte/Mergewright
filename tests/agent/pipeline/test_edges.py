"""The routing edges (pipeline/edges.py) read only the typed state."""

from langgraph.graph import END

from mergewright.agent.pipeline import (
    next_after_plan_check,
    next_after_planned_tools,
    next_after_planned_validator,
    next_after_planner,
    next_after_planner_tools,
    next_after_start_replan,
)


def test_the_planner_edges_read_only_the_typed_state():
    running = {"status": "RUNNING", "planner_out_of_steps": False, "scope": ""}
    asked = {
        "role": "assistant",
        "content": "",
        "tool_calls": [{"function": {"name": "read_file"}}],
    }
    submitted = {**asked, "tool_calls": [{"function": {"name": "submit_plan"}}]}
    replied = {"role": "assistant", "content": "done"}

    assert next_after_planner({**running, "status": "FAILED_BUDGET"}) == END
    assert next_after_planner({**running, "planner_out_of_steps": True}) == "plan_check"
    assert next_after_planner({**running, "messages": [asked]}) == "planner_tools"
    assert next_after_planner({**running, "messages": [replied]}) == "plan_check"
    assert next_after_planner_tools({"messages": [asked, {"role": "tool"}]}) == "planner"
    assert next_after_planner_tools({"messages": [submitted, {"role": "tool"}]}) == "plan_check"
    assert next_after_plan_check({**running, "status": "PLAN_ONLY"}) == END
    assert next_after_plan_check({**running, "scope": "local"}) == "local"
    assert next_after_plan_check(running) == "retry"


def test_the_replan_edges_read_only_the_typed_state():
    running = {"status": "RUNNING", "replan_reason": "why"}
    for edge in (next_after_planned_tools, next_after_planned_validator):
        assert edge(running) == "start_replan"
        assert edge({**running, "status": "FAILED_NO_FIX"}) == END
    assert next_after_planned_validator({"status": "RUNNING", "replan_reason": ""}) == "coder"
    assert next_after_start_replan({"status": "RUNNING"}) == "planner"
    assert next_after_start_replan({"status": "FAILED_POLICY"}) == END
