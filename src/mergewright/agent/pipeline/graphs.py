"""The graph builders of every system, and the helpers that add each part to a graph."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import replace
from typing import Any

from langgraph.graph import END, START, StateGraph

from mergewright.agent.checks import Finding
from mergewright.agent.graph import (
    AgentDeps,
    assemble_graph,
    coder_step,
    next_after_coder,
    next_after_tools,
    next_after_validator,
    tools_step,
    validator_step,
)
from mergewright.agent.pipeline.edges import (
    next_after_coder_tools,
    next_after_plan_check,
    next_after_planned_tools,
    next_after_planned_validator,
    next_after_planner,
    next_after_planner_tools,
    next_after_repro_check,
    next_after_start_replan,
    next_after_tester,
    next_after_tester_tools,
)
from mergewright.agent.pipeline.ledger import LedgerState, guarded_tools_step, ledger_validator_step
from mergewright.agent.pipeline.planning import (
    PlannerState,
    final_finish,
    finished_step,
    plan_check_step,
    planned_tools_step,
    planned_validator_step,
    planner_deps,
    planner_step,
    planner_tools_step,
    resume_coder_step,
    run_checks,
    start_planner_step,
    start_replan_step,
    start_s0_coder_step,
)
from mergewright.agent.pipeline.tester import (
    TesterState,
    coder_tools_step,
    frozen_test_changed,
    repro_check_step,
    repro_still_failing,
    reproduced_step,
    start_coder_step,
    tester_deps,
    tester_step,
)
from mergewright.agent.tools import (
    BT_CODER_TOOLS,
    BTP_CODER_TOOLS,
    S0_CODER_TOOLS,
    Workspace,
)

# --- Graphs --------------------------------------------------------------------------------


def build_base_l_graph(deps: AgentDeps):
    """The base_l system (P2-L): Base plus the attempt ledger and the loop guards."""
    started = deps.clock()
    graph = StateGraph(LedgerState)
    graph.add_node("coder", lambda state: coder_step(state, deps, started))
    graph.add_node("tools", lambda state: guarded_tools_step(state, deps))
    graph.add_node("validator", lambda state: ledger_validator_step(state, deps)[0])
    graph.add_edge(START, "coder")
    _add_coder_edges(graph)
    return graph.compile()


def build_s0_graph(deps: AgentDeps):
    """The s0 system (P2-27): the Planner, then one patch with no execution feedback."""
    started = deps.clock()
    coder = final_finish(_bt_coder_deps(deps, S0_CODER_TOOLS))
    once = replace(coder, limits=replace(deps.limits, max_test_attempts=1))
    graph = StateGraph(PlannerState)
    graph.add_edge(START, "start_planner")
    _add_planner(graph, deps, started, when_local="start_coder")
    graph.add_node("start_coder", start_s0_coder_step)
    graph.add_node("coder", lambda state: coder_step(state, coder, started))
    graph.add_node("tools", lambda state: tools_step(state, coder))
    graph.add_node("validator", lambda state: validator_step(state, once))
    graph.add_edge("start_coder", "coder")
    graph.add_conditional_edges("coder", next_after_coder, ["tools", "validator", END])
    graph.add_conditional_edges("tools", next_after_tools, ["coder", "validator"])
    graph.add_edge("validator", END)
    return graph.compile()


def build_s1_graph(deps: AgentDeps):
    """The s1 system (P2-27): Base's loop, where finished_step stands in for the gate."""
    started = deps.clock()
    coder = final_finish(deps)
    return assemble_graph(
        coder=lambda state: coder_step(state, coder, started),
        tools=lambda state: tools_step(state, coder),
        validator=finished_step,
        after_coder=next_after_coder,
        after_tools=next_after_tools,
        after_validator=next_after_validator,
    ).compile()


def build_tester_only_graph(deps: AgentDeps):
    """The tester-only system (step 18a): the Tester and the check, with no Coder."""
    graph = StateGraph(TesterState)
    _add_tester(graph, deps, deps.clock(), when_valid="reproduced")
    graph.add_node("reproduced", reproduced_step)
    graph.add_edge("reproduced", END)
    return graph.compile()


def build_bt_graph(deps: AgentDeps):
    """The b_t system (step 18b): Base plus the Tester as the gate, and nothing else new.

    After a valid test, Base's Coder loop runs as in Base, with two changes: the Coder starts
    from the Tester's test, and the Validator also requires that test to pass. The Coder's
    edit guard also protects test/ folders and *_test.py files (LLD L12).
    """
    started = deps.clock()
    graph = StateGraph(TesterState)
    _add_tester(graph, deps, started, when_valid="start_coder")
    graph.add_node("start_coder", start_coder_step)
    _add_coder(graph, deps, started, entry="start_coder")
    return graph.compile()


def build_s2_graph(deps: AgentDeps):
    """The s2 system (step 20): b_tp plus the checks on a patch that passes the tests."""
    return _build_planned_graph(deps, run_checks)


def build_btp_graph(deps: AgentDeps):
    """The b_tp system (step 19): b_t plus the Planner and the scope check.

    After a valid test, the Planner reads the code and submits a plan. A local plan goes to
    b_t's Coder loop, which starts from the test and the plan; any other plan ends the run. The
    loop also has base_l's ledger and guards, and it may go back to the Planner once (P2-16).
    """
    return _build_planned_graph(deps)


def _build_planned_graph(
    deps: AgentDeps, check: Callable[[PlannerState, AgentDeps], list[Finding]] | None = None
):
    """b_tp's graph. check: the checks its Validator runs once the tests pass (s2)."""
    started = deps.clock()
    graph = StateGraph(PlannerState)
    _add_tester(graph, deps, started, when_valid="start_planner")
    _add_planner(graph, deps, started, when_local="start_coder_with_plan")
    graph.add_node("start_coder_with_plan", lambda state: resume_coder_step(state, deps))
    graph.add_node("start_replan", lambda state: start_replan_step(state, deps))
    graph.add_conditional_edges("start_replan", next_after_start_replan, ["planner", END])
    coder = _bt_coder_deps(deps, BTP_CODER_TOOLS)
    graph.add_node("coder", lambda state: coder_step(state, coder, started))
    graph.add_node("tools", lambda state: planned_tools_step(state, coder))

    def validator(state: PlannerState) -> dict[str, Any]:
        checks = (lambda: check(state, coder)) if check else None
        return planned_validator_step(state, coder, checks)

    graph.add_node("validator", validator)
    graph.add_edge("start_coder_with_plan", "coder")
    graph.add_conditional_edges("coder", next_after_coder, ["tools", "validator", END])
    graph.add_conditional_edges(
        "tools", next_after_planned_tools, ["coder", "validator", "start_replan", END]
    )
    graph.add_conditional_edges(
        "validator", next_after_planned_validator, ["coder", "start_replan", END]
    )
    return graph.compile()


def _add_planner(graph: StateGraph, deps: AgentDeps, started: float, when_local: str) -> None:
    """Add the Planner part (see the module docstring); a local plan goes to when_local."""
    planner = planner_deps(deps)
    graph.add_node("start_planner", lambda state: start_planner_step(state, deps))
    graph.add_node("planner", lambda state: planner_step(state, planner, started))
    graph.add_node("planner_tools", lambda state: planner_tools_step(state, planner))
    graph.add_node("plan_check", lambda state: plan_check_step(state, deps))
    graph.add_edge("start_planner", "planner")
    graph.add_conditional_edges("planner", next_after_planner, ["planner_tools", "plan_check", END])
    graph.add_conditional_edges(
        "planner_tools", next_after_planner_tools, ["plan_check", "planner"]
    )
    graph.add_conditional_edges(
        "plan_check",
        next_after_plan_check,
        {"local": when_local, "retry": "planner", END: END},
    )


def _bt_coder_deps(deps: AgentDeps, tools: tuple[str, ...]) -> AgentDeps:
    """The same deps, acting as the Coder of b_t and later: its tools and its edit guard."""
    workspace = Workspace(deps.workspace.root, protect_all_tests=True)
    return replace(deps, workspace=workspace, tools=tools)


def _add_coder(graph: StateGraph, deps: AgentDeps, started: float, entry: str) -> None:
    """Add b_t's Coder loop and Validator after the node entry, which starts the Coder."""
    coder = _bt_coder_deps(deps, BT_CODER_TOOLS)
    graph.add_node("coder", lambda state: coder_step(state, coder, started))
    graph.add_node("tools", lambda state: coder_tools_step(state, coder))

    def validator(state: TesterState) -> dict[str, Any]:
        """Base's Validator, which here also requires the Tester's tests to pass, unchanged."""
        update = validator_step(state, coder, must_pass=lambda: repro_still_failing(state, coder))
        return frozen_test_changed(state, coder) or update

    graph.add_node("validator", validator)
    graph.add_edge(entry, "coder")
    _add_coder_edges(graph)


def _add_coder_edges(graph: StateGraph) -> None:
    """Base's Coder <-> Validator edges, where the tools may also end the run."""
    graph.add_conditional_edges("coder", next_after_coder, ["tools", "validator", END])
    graph.add_conditional_edges("tools", next_after_coder_tools, ["coder", "validator", END])
    graph.add_conditional_edges("validator", next_after_validator, ["coder", END])


def _add_tester(graph: StateGraph, deps: AgentDeps, started: float, when_valid: str) -> None:
    """Add the Tester part (see the module docstring); a valid test goes to when_valid."""
    tester = tester_deps(deps)
    # tester_step (coder_step plus the cap rule) and tools_step are the shared agent nodes;
    # tester_deps makes them the Tester.
    graph.add_node("tester", lambda state: tester_step(state, tester, started))
    graph.add_node("tester_tools", lambda state: tools_step(state, tester))
    graph.add_node("repro_check", lambda state: repro_check_step(state, deps))
    graph.add_edge(START, "tester")
    graph.add_conditional_edges("tester", next_after_tester, ["tester_tools", "repro_check", END])
    graph.add_conditional_edges("tester_tools", next_after_tester_tools, ["tester", "repro_check"])
    graph.add_conditional_edges(
        "repro_check", next_after_repro_check, {"valid": when_valid, "retry": "tester", END: END}
    )
