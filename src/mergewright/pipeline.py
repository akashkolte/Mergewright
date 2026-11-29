"""The Phase 2 pipeline: agents and checks around the Coder (docs/plans/phase-2.html).

This file starts with the first part: the Tester and the reproduction check. The Tester is an
LLM agent that writes one test showing the bug; the check is code that decides if the test is
good enough (repro.py). Code, never an LLM, decides where the run goes next.

    START -> tester -> tools -> tester ...      (the Tester reads code and writes its test)
             tools -> repro_check               (the Tester called submit_test)
             tester -> repro_check              (the Tester replied without a tool call)
             repro_check -> tester              (not valid, one retry left)
             repro_check -> reproduced -> END   (valid: DONE, in the tester-only system)
             repro_check -> END                 (not valid twice: NOT_REPRODUCED)
             tester -> END                      (FAILED_BUDGET, FAILED_INFRA or FAILED_ERROR)

The Tester reuses the Coder's agent nodes (graph.coder_step and graph.tools_step), with its
own name, tools and step cap. See "Step 18 low-level design" in docs/plans/phase-2-prs.md.
"""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path
from typing import Any

from langgraph.graph import END, START, StateGraph

from mergewright.graph import AgentDeps, AgentState, coder_step, tools_step
from mergewright.prompts import TESTER_SYSTEM_PROMPT, repro_retry_message, tester_message
from mergewright.repomap import repo_map
from mergewright.repro import ReproResult, check_reproduction, repro_section
from mergewright.sandbox import CanaryLeakError
from mergewright.sandbox.docker import GIT
from mergewright.tools import TESTER_TOOLS

TESTER_MAX_STEPS = 20  # the Tester's share of the run's 50 steps (LLD L6)
REPRO_TRIES = 2  # the first try, plus one retry with the check's reason (LLD L8)


class TesterState(AgentState):
    """The Base state, plus what the reproduction check found. Edges read only these fields."""

    repro_path: str  # the Tester's test file, once the check found it valid
    repro_test_ids: list[str]  # its tests, once valid; the Coder must make them pass
    repro_reasons: list[str]  # the check's reason on each try: "ok", or why not valid


def initial_tester_state(issue: str, workspace_root: Path) -> TesterState:
    """The Tester's first messages: its rules, then the issue and the repo map."""
    return {
        "messages": [
            {"role": "system", "content": TESTER_SYSTEM_PROMPT},
            {"role": "user", "content": tester_message(issue, repo_map(workspace_root))},
        ],
        "steps": 0,
        "test_attempts": 0,
        "status": "RUNNING",
        "reason": "",
        "repro_path": "",
        "repro_test_ids": [],
        "repro_reasons": [],
    }


def tester_deps(deps: AgentDeps, max_steps: int = TESTER_MAX_STEPS) -> AgentDeps:
    """The same deps, acting as the Tester: its name, its tools and its step cap.

    The cap never goes above the run's own cap, so all agents together stay within Base's
    budget.
    """
    cap = min(max_steps, deps.limits.max_steps)
    return replace(
        deps, agent="tester", tools=TESTER_TOOLS, limits=replace(deps.limits, max_steps=cap)
    )


# --- Nodes ---------------------------------------------------------------------------------


def repro_check_step(state: TesterState, deps: AgentDeps) -> dict[str, Any]:
    """Check the Tester's test file, then decide: valid, one more try, or NOT_REPRODUCED."""
    try:
        path, patch = repro_section(deps.sandbox.diff())
    except CanaryLeakError:
        return {"status": "FAILED_POLICY", "reason": "the canary is in the Tester's test file"}
    if path:
        result = check_reproduction(
            deps.sandbox, _base_commit(deps), patch, deps.test_command, path,
            timeout_s=deps.limits.tool_timeout_s,
        )  # fmt: skip
    else:
        result = ReproResult(False, "no_file", [])
    reasons = [*state["repro_reasons"], result.reason]
    deps.log.event(
        "repro_check",
        attempt=len(reasons),
        path=path,
        valid=result.valid,
        reason=result.reason,
        outcomes=result.outcomes_per_run,
    )
    if result.valid:
        test_ids = sorted(result.outcomes_per_run[0])
        return {"repro_reasons": reasons, "repro_path": path, "repro_test_ids": test_ids}
    if len(reasons) >= REPRO_TRIES:
        reason = f"no valid reproduction test after {len(reasons)} tries: {result.reason}"
        return {"repro_reasons": reasons, "status": "NOT_REPRODUCED", "reason": reason}
    retry = {"role": "user", "content": repro_retry_message(result.reason, result.output)}
    return {"repro_reasons": reasons, "messages": [*state["messages"], retry]}


def reproduced_step(state: TesterState) -> dict[str, Any]:
    """End of the tester-only system: the test is valid, and no Coder runs."""
    return {
        "status": "DONE",
        "reason": f"the reproduction test shows the bug: {state['repro_path']}",
    }


def _base_commit(deps: AgentDeps) -> str:
    """The commit the workspace is on. Agents never commit, so it is the task's base commit."""
    result = deps.sandbox.exec([*GIT, "rev-parse", "HEAD"], timeout_s=60)
    return result.output.strip()


# --- Edges (code reads typed state; never an LLM) ------------------------------------------


def next_after_tester(state: TesterState) -> str:
    if state["status"] != "RUNNING":
        return END
    return "tools" if state["messages"][-1].get("tool_calls") else "repro_check"


def next_after_tester_tools(state: TesterState) -> str:
    """To the check when the Tester's last message called submit_test; else back to it."""
    assistant = next(m for m in reversed(state["messages"]) if m["role"] == "assistant")
    names = [call["function"]["name"] for call in assistant.get("tool_calls", [])]
    return "repro_check" if "submit_test" in names else "tester"


def next_after_repro_check(state: TesterState) -> str:
    if state["status"] != "RUNNING":
        return END
    return "valid" if state["repro_test_ids"] else "retry"


# --- Graphs --------------------------------------------------------------------------------


def build_tester_only_graph(deps: AgentDeps, tester_max_steps: int = TESTER_MAX_STEPS):
    """The tester-only system (step 18a): the Tester and the check, with no Coder."""
    started = deps.clock()
    tester = tester_deps(deps, tester_max_steps)
    graph = StateGraph(TesterState)
    # coder_step and tools_step are the shared agent nodes; tester_deps makes them the Tester.
    graph.add_node("tester", lambda state: coder_step(state, tester, started))
    graph.add_node("tools", lambda state: tools_step(state, tester))
    graph.add_node("repro_check", lambda state: repro_check_step(state, deps))
    graph.add_node("reproduced", reproduced_step)
    graph.add_edge(START, "tester")
    graph.add_conditional_edges("tester", next_after_tester, ["tools", "repro_check", END])
    graph.add_conditional_edges("tools", next_after_tester_tools, ["tester", "repro_check"])
    graph.add_conditional_edges(
        "repro_check", next_after_repro_check, {"valid": "reproduced", "retry": "tester", END: END}
    )
    graph.add_edge("reproduced", END)
    return graph.compile()
