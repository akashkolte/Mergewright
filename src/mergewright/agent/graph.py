"""The workflow graph: a bounded Coder <-> Validator loop in LangGraph.

The Validator is code, not an agent: it runs the full test suite after the Coder finishes.
Today it checks one rule, the regression gate (testing.gate). Phase 2 adds the reproduction
test (PR 11) and the checks on the patch (step 20) to the same node. The Tester of Phase 2 is
an LLM agent that writes a reproduction test; it is not this node.

    START -> coder -> tools -> coder ...        (the model calls read/search/edit tools)
             tools -> validator                (the model called finish)
             coder -> validator                (the model replied without a tool call)
             validator -> coder                (tests fail, attempts left)
             validator -> END                  (DONE, or FAILED_NO_FIX)
             coder -> END                      (FAILED_BUDGET, FAILED_INFRA or FAILED_ERROR)

The node bodies are plain functions that take their deps as an argument, so a durable runtime
(spec Section 4.2) can reuse them. This module has no Temporal code.
"""

from __future__ import annotations

import time
from collections.abc import Callable, Mapping
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Literal, TypedDict

from langgraph.graph import END, START, StateGraph

from mergewright.agent.prompts import CODER_SYSTEM_PROMPT, issue_message, test_failure_message
from mergewright.agent.runlog import RunLog
from mergewright.agent.tools import (
    CODER_TOOLS,
    TOOLS,
    ToolResult,
    ToolSpec,
    Workspace,
    execute,
    run_tests_for_coder,
)
from mergewright.config import Limits
from mergewright.llm import LLMClient, LLMError, LLMUnavailable
from mergewright.sandbox import Sandbox
from mergewright.testing import DEFAULT_TEST_COMMAND, confirm_failures, gate, run_tests

Status = Literal[
    "RUNNING",
    "DONE",
    "FAILED_NO_FIX",
    "FAILED_BUDGET",
    "FAILED_INFRA",
    "FAILED_ERROR",
    "FAILED_POLICY",
    # Abstentions (Phase 2): the run declines to write a fix. No graph produces them yet.
    "NOT_REPRODUCED",  # no valid failing test for the issue
    "PLAN_ONLY",  # the fix is too big for an autonomous run; only the plan is posted
    "TEST_DISPUTED",  # the Coder says the reproduction test is wrong
]


class AgentState(TypedDict):
    messages: list[dict[str, Any]]
    steps: int  # LLM calls so far
    test_attempts: int
    status: Status
    reason: str


@dataclass
class AgentDeps:
    """Everything the nodes need from outside. Injected, so tests can use fakes."""

    llm: LLMClient
    workspace: Workspace  # host side, for the file tools
    log: RunLog
    sandbox: Sandbox  # where the workspace is mounted and the tests run
    limits: Limits = field(default_factory=Limits)
    clock: Callable[[], float] = time.monotonic
    test_command: str = DEFAULT_TEST_COMMAND
    # FAILED and ERROR ids at base: the gate ignores them, and the Coder sees them marked.
    known_failing: frozenset[str] = frozenset()
    # The agent these nodes act for: its name in the run log, and the only tools it may call.
    # The Coder by default; the Tester (Phase 2) reuses the same nodes with its own values.
    agent: str = "coder"
    tools: tuple[str, ...] = CODER_TOOLS
    # What the model is told about each tool. s0 and s1 describe finish in their own words.
    specs: Mapping[str, ToolSpec] = field(default_factory=lambda: TOOLS)


# Builds a run's first state from the issue, the workspace and the limits. Each system names one.
StartState = Callable[[str, Path, Limits], dict[str, Any]]


def start_base(issue: str, workspace_root: Path, limits: Limits) -> AgentState:
    """Base's first state: only the issue is needed."""
    return initial_state(issue)


def initial_state(issue: str) -> AgentState:
    return {
        "messages": [
            {"role": "system", "content": CODER_SYSTEM_PROMPT},
            {"role": "user", "content": issue_message(issue)},
        ],
        "steps": 0,
        "test_attempts": 0,
        "status": "RUNNING",
        "reason": "",
    }


# Node bodies. Each runtime wraps them: build_graph below runs them in-process, and a durable
# runtime calls them from its own nodes. They take deps as an argument, so one graph can serve
# many runs.


def coder_step(state: AgentState, deps: AgentDeps, started: float) -> dict[str, Any]:
    """One LLM call. started is the run's start time on deps.clock, for the wall-clock cap."""
    if state["steps"] >= deps.limits.max_steps:
        return {"status": "FAILED_BUDGET", "reason": f"step cap {deps.limits.max_steps}"}
    if deps.clock() - started > deps.limits.wall_clock_s:
        return {"status": "FAILED_BUDGET", "reason": f"wall clock {deps.limits.wall_clock_s}s"}
    step = state["steps"] + 1
    begin = deps.clock()
    try:
        response = deps.llm.complete(
            state["messages"], [deps.specs[n].schema() for n in deps.tools]
        )
    except LLMError as exc:
        deps.log.event("llm_error", step=step, error=str(exc))
        status = "FAILED_INFRA" if isinstance(exc, LLMUnavailable) else "FAILED_ERROR"
        return {"status": status, "reason": str(exc), "steps": step}
    deps.log.event(
        "llm_call",
        step=step,
        model=deps.llm.model,
        tool_calls=[call.name for call in response.tool_calls],
        content=response.content,
        prompt_tokens=response.prompt_tokens,
        completion_tokens=response.completion_tokens,
        seconds=round(deps.clock() - begin, 3),
    )
    return {"messages": [*state["messages"], response.as_message()], "steps": step}


def tools_step(state: AgentState, deps: AgentDeps) -> dict[str, Any]:
    """Run the tool calls in the last assistant message."""
    results = []
    for call in state["messages"][-1].get("tool_calls", []):
        result = run_tool_call(call, deps)
        results.append({"role": "tool", "tool_call_id": call["id"], "content": result.output})
    return {"messages": [*state["messages"], *results]}


def run_tool_call(
    call: dict[str, Any], deps: AgentDeps, decided: ToolResult | None = None
) -> ToolResult:
    """Run one tool call from the model, log it, and return its result, canary redacted.

    decided: a result the caller already decided (the tool is then not run), for example a
    refused dispute_test in b_t. It is logged like any other call.
    """
    name, args = call["function"]["name"], call["function"]["arguments"]
    begin = deps.clock()
    if decided is not None:
        result = decided
    elif name == "run_tests" and name in deps.tools:
        result = run_tests_for_coder(
            deps.sandbox,
            deps.test_command,
            args,
            deps.limits.tool_timeout_s,
            deps.known_failing,
        )
    else:
        result = execute(name, args, deps.workspace, deps.tools)
    # A command in the sandbox can copy the canary into a workspace file.
    output, leaked = deps.sandbox.canary.redact(result.output)
    deps.log.event(
        "tool_call",
        agent=deps.agent,
        tool=name,
        args=args,
        ok=result.ok,
        output=output,
        canary_leaked=leaked,
        seconds=round(deps.clock() - begin, 3),
    )
    return ToolResult(result.ok, output)


# Extra tests a system requires to pass, beyond the suite: (ids still failing, their output).
MustPass = Callable[[], tuple[list[str], str]]


def validator_step(
    state: AgentState, deps: AgentDeps, must_pass: MustPass | None = None
) -> dict[str, Any]:
    """Run the test suite and decide: done, give up, or send the failures to the coder.

    must_pass adds tests that must pass too. Base has none; b_t requires the Tester's
    reproduction tests (Phase 2, LLD L13).
    """
    attempt = state["test_attempts"] + 1
    problems, log_tail = run_gate(deps, attempt, must_pass)
    if not problems:
        return {"test_attempts": attempt, "status": "DONE", "reason": "all tests pass"}
    return reject_attempt(state, deps, test_failure_message(problems, log_tail))


def run_gate(
    deps: AgentDeps, attempt: int, must_pass: MustPass | None = None
) -> tuple[list[str], str]:
    """Run the test suite and log it: (the tests that block the change, the output's end)."""
    begin = deps.clock()
    report = run_tests(deps.sandbox, deps.test_command, timeout_s=deps.limits.tool_timeout_s)
    problems, flaky = confirm_failures(
        deps.sandbox,
        deps.test_command,
        gate(report, deps.known_failing),
        deps.limits.tool_timeout_s,
    )
    log_tail = report.log_tail
    if must_pass:
        still_failing, output = must_pass()
        problems = [*problems, *(test for test in still_failing if test not in problems)]
        log_tail = output if still_failing else log_tail  # show the Coder why those fail
    deps.log.event(
        "tool_call",
        agent="validator",
        tool="run_tests",
        args="{}",
        ok=not problems,
        output=report.log_tail,
        seconds=round(deps.clock() - begin, 3),
    )
    deps.log.event("test_result", attempt=attempt, problems=problems, flaky=flaky, **asdict(report))
    return problems, log_tail


def reject_attempt(
    state: AgentState, deps: AgentDeps, feedback: str, why: str = "tests still fail"
) -> dict[str, Any]:
    """Count a rejected attempt: give up after the last one, else send feedback to the Coder."""
    attempt = state["test_attempts"] + 1
    if attempt >= deps.limits.max_test_attempts:
        return {
            "test_attempts": attempt,
            "status": "FAILED_NO_FIX",
            "reason": f"{why} after {attempt} attempts",
        }
    message = {"role": "user", "content": feedback}
    return {"test_attempts": attempt, "messages": [*state["messages"], message]}


def next_after_coder(state: AgentState) -> str:
    if state["status"] != "RUNNING":
        return END
    return "tools" if state["messages"][-1].get("tool_calls") else "validator"


def next_after_tools(state: AgentState) -> str:
    """To the Validator when the assistant message whose calls just ran called finish."""
    assistant = next(m for m in reversed(state["messages"]) if m["role"] == "assistant")
    names = [call["function"]["name"] for call in assistant.get("tool_calls", [])]
    return "validator" if "finish" in names else "coder"


def next_after_validator(state: AgentState) -> str:
    return END if state["status"] != "RUNNING" else "coder"


def assemble_graph(
    *,
    coder: Callable[..., Any],
    tools: Callable[..., Any],
    validator: Callable[..., Any],
    after_coder: Callable[..., Any],
    after_tools: Callable[..., Any],
    after_validator: Callable[..., Any],
) -> StateGraph:
    """The Coder <-> Validator topology, with the given node and edge functions. Not compiled."""
    graph = StateGraph(AgentState)
    for name, node in (("coder", coder), ("tools", tools), ("validator", validator)):
        graph.add_node(name, node)
    graph.add_edge(START, "coder")
    graph.add_conditional_edges("coder", after_coder, ["tools", "validator", END])
    graph.add_conditional_edges("tools", after_tools, ["coder", "validator"])
    graph.add_conditional_edges("validator", after_validator, ["coder", END])
    return graph


# Builds and compiles one run's graph from its dependencies. Each system names one (evaluation.py).
GraphBuilder = Callable[[AgentDeps], Any]


def build_graph(deps: AgentDeps):
    """Build and compile the in-process graph for one run: the Base system's graph."""
    started = deps.clock()
    return assemble_graph(
        coder=lambda state: coder_step(state, deps, started),
        tools=lambda state: tools_step(state, deps),
        validator=lambda state: validator_step(state, deps),
        after_coder=next_after_coder,
        after_tools=next_after_tools,
        after_validator=next_after_validator,
    ).compile()


def recursion_limit(limits: Limits) -> int:
    """LangGraph's superstep cap. Must sit above our own step cap, so our cap decides."""
    # 20: the nodes that are neither a step nor an attempt (the checks and the hand-overs).
    return limits.max_steps * 2 + limits.max_test_attempts + 20
