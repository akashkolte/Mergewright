"""The routing edges: code reads the typed state and picks the next node; never an LLM."""

from __future__ import annotations

from langgraph.graph import END

from mergewright.agent.graph import (
    AgentState,
    next_after_tools,
    next_after_validator,
)
from mergewright.agent.pipeline.planning import PlannerState
from mergewright.agent.pipeline.tester import TesterState, last_calls


def next_after_coder_tools(state: AgentState) -> str:
    """Base's edge after the tools, but a dispute (b_t) or a loop (base_l) ends the run."""
    return END if state["status"] != "RUNNING" else next_after_tools(state)


# --- Edges (code reads typed state; never an LLM) ------------------------------------------


def next_after_tester(state: TesterState) -> str:
    if state["status"] != "RUNNING":
        return END
    if state["tester_out_of_steps"]:
        return "repro_check"
    return "tester_tools" if state["messages"][-1].get("tool_calls") else "repro_check"


def next_after_tester_tools(state: TesterState) -> str:
    """To the check when the Tester's last message called submit_test; else back to it."""
    return "repro_check" if "submit_test" in last_calls(state) else "tester"


def next_after_repro_check(state: TesterState) -> str:
    if state["status"] != "RUNNING":
        return END
    return "valid" if state["repro_test_ids"] else "retry"


def next_after_planner(state: PlannerState) -> str:
    if state["status"] != "RUNNING":
        return END
    if state["planner_out_of_steps"]:
        return "plan_check"
    return "planner_tools" if state["messages"][-1].get("tool_calls") else "plan_check"


def next_after_planner_tools(state: PlannerState) -> str:
    """To the check when the Planner's last message called submit_plan; else back to it."""
    return "plan_check" if "submit_plan" in last_calls(state) else "planner"


def next_after_plan_check(state: PlannerState) -> str:
    if state["status"] != "RUNNING":
        return END
    return "local" if state["scope"] == "local" else "retry"


def next_after_planned_tools(state: PlannerState) -> str:
    """b_t's edge after the tools, but plan_wrong goes to the replan."""
    if state["status"] == "RUNNING" and state["replan_reason"]:
        return "start_replan"
    return next_after_coder_tools(state)


def next_after_planned_validator(state: PlannerState) -> str:
    """Base's edge after the Validator, but a wrong plan goes to the replan."""
    if state["status"] == "RUNNING" and state["replan_reason"]:
        return "start_replan"
    return next_after_validator(state)


def next_after_start_replan(state: PlannerState) -> str:
    return END if state["status"] != "RUNNING" else "planner"
