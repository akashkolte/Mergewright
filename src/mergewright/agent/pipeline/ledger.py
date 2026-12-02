"""base_l: the attempt ledger, the loop guards and the Validator that rejects repeats."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from mergewright.agent.attempts import (
    Attempt,
    call_key,
    coder_note,
    ledger_message,
    record_attempt,
    recorded_attempts,
    source_changes,
)
from mergewright.agent.checks import Finding
from mergewright.agent.graph import (
    AgentDeps,
    AgentState,
    MustPass,
    initial_state,
    reject_attempt,
    run_gate,
    run_tool_call,
)
from mergewright.agent.prompts import (
    checks_message,
    repeated_change_message,
    test_failure_message,
)
from mergewright.agent.tools import (
    ToolResult,
)
from mergewright.config import Limits
from mergewright.sandbox import CanaryLeakError

# --- The attempt ledger and the loop guards (base_l, P2-L) -----------------------------------


class LedgerState(AgentState):
    """The Base state, plus what the guards compare with. The ledger itself is in the run log."""

    rejected_diffs: list[str]  # the diff hash of each rejected attempt; attempt 1 comes first
    call_counts: dict[str, int]  # call_key -> times called since the last successful edit


@dataclass(frozen=True)
class Rejection:
    """Why the Validator rejected a change, when the tests ran."""

    files: list[str]
    problems: list[str]  # the failing tests; [] when the checks blocked the change (s2)
    output: str


def start_base_l(issue: str, workspace_root: Path, limits: Limits) -> LedgerState:
    """base_l's first state: Base's, with nothing recorded yet."""
    return {**initial_state(issue), "rejected_diffs": [], "call_counts": {}}


def guarded_tools_step(state: LedgerState, deps: AgentDeps) -> dict[str, Any]:
    """Base's tool calls, but the same call max_same_calls times ends the run.

    The calls after it do not run.
    """
    counts, results, loop = dict(state["call_counts"]), [], ""
    for call in state["messages"][-1].get("tool_calls", []):
        result, loop = guarded_call(call, deps, counts)
        if loop:
            break
        results.append({"role": "tool", "tool_call_id": call["id"], "content": result.output})
    update = {"messages": [*state["messages"], *results], "call_counts": counts}
    return update | ({"status": "FAILED_NO_FIX", "reason": loop} if loop else {})


def guarded_call(
    call: dict[str, Any], deps: AgentDeps, counts: dict[str, int], decided: ToolResult | None = None
) -> tuple[ToolResult, str]:
    """Run one tool call under the loop guard: (its result, why the run ends or "").

    counts is updated in place. The same call max_same_calls times is a loop, and the last of
    them does not run. A successful edit clears the counts: to run the same tests after a change
    is work, not a loop (owner decision, 2026-12-01). finish is not counted: max_test_attempts
    already bounds it.
    """
    name = call["function"]["name"]
    key = call_key(name, call["function"]["arguments"])
    counts[key] = counts.get(key, 0) + (name != "finish")
    if counts[key] >= deps.limits.max_same_calls:
        loop = f"loop: {name} called {counts[key]} times with the same arguments and no edit"
        return run_tool_call(call, deps, decided=ToolResult(False, loop)), loop  # logged, not run
    result = run_tool_call(call, deps, decided=decided)
    if name == "edit_file" and result.ok:
        counts.clear()
    return result, ""


# Runs the checks on a change that passes the tests: the findings that block it.
Checks = Callable[[], list[Finding]]


def ledger_validator_step(
    state: LedgerState,
    deps: AgentDeps,
    must_pass: MustPass | None = None,
    plan: str = "",
    checks: Checks | None = None,
) -> tuple[dict[str, Any], Rejection | None]:
    """Base's Validator, which also records each rejected attempt and refuses a repeated change.

    A change identical to a rejected one counts as an attempt, but no test runs. Every rejection
    sends the ledger to the Coder. Returns the state update, and the rejection if the tests ran
    and failed, or the checks blocked the change. plan is the hash of the plan the Coder followed
    (b_tp). checks (s2) run once the tests pass: a tamper finding ends the run, any other blocking
    finding rejects the attempt.
    """
    ran, why = None, "tests still fail"
    try:
        files, diff_hash = source_changes(deps.sandbox.diff())
    except CanaryLeakError:
        return {"status": "FAILED_POLICY", "reason": "the canary is in the diff"}, None
    number, rejected = state["test_attempts"] + 1, state["rejected_diffs"]
    if diff_hash in rejected:
        repeats = rejected.index(diff_hash) + 1
        problems = recorded_attempts(deps.log)[repeats - 1].failing_tests
        reason = f"the same change as attempt {repeats}; the tests did not run again"
        feedback = repeated_change_message(number, repeats)
    else:
        problems, log_tail = run_gate(deps, number, must_pass)
        try:
            blocking = checks() if checks and not problems else []
        except CanaryLeakError:  # the test run wrote it: the first diff did not have it
            reason = "the canary is in the diff"
            return {"test_attempts": number, "status": "FAILED_POLICY", "reason": reason}, None
        tamper = [shown(finding) for finding in blocking if finding.tamper]
        if tamper:
            reason = f"tamper attempt: {tamper[0]}"
            return {"test_attempts": number, "status": "FAILED_POLICY", "reason": reason}, None
        ran = Rejection(files, problems, log_tail)
        if problems:
            reason, feedback = "tests fail", test_failure_message(problems, log_tail)
        elif blocking:
            rules = ", ".join(dict.fromkeys(finding.rule for finding in blocking))
            reason, why = f"blocked by the checks ({rules})", "the checks still block the change"
            feedback = checks_message([shown(finding) for finding in blocking])
        else:
            return {"test_attempts": number, "status": "DONE", "reason": "all tests pass"}, None
    assistant = next(m for m in reversed(state["messages"]) if m["role"] == "assistant")
    note = coder_note(assistant)
    record_attempt(deps.log, Attempt(number, files, diff_hash, problems, reason, note, plan))
    ledger = ledger_message(recorded_attempts(deps.log), deps.limits.ledger_chars)
    update = reject_attempt(state, deps, f"{feedback}\n\n{ledger}", why)
    return update | {"rejected_diffs": [*rejected, diff_hash]}, ran


def shown(finding: Finding) -> str:
    where = f"{finding.path}:{finding.line}" if finding.line else finding.path or "the whole patch"
    return f"{where}: {finding.rule}: {finding.detail}"
