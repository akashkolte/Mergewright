"""The Phase 2 pipeline: agents and checks around the Coder (docs/plans/phase-2.html).

The Tester starts every system but base_l, s0 and s1, which are described last. It is an LLM
agent that writes one test showing the bug; the check is code that decides if the test is good
enough (repro.py). Code, never an LLM, decides where the run goes next.

The Tester part, the same in all systems that have it:

    START -> tester -> tester_tools -> tester ...   (the Tester reads code and writes its test)
             tester_tools -> repro_check            (the Tester called submit_test)
             tester -> repro_check                  (the Tester replied without a tool call,
                                                     or used its own step cap: no retry then)
             repro_check -> tester                  (not valid, one retry left)
             repro_check -> END                     (not valid twice: NOT_REPRODUCED)
             tester -> END                          (FAILED_BUDGET, FAILED_INFRA or FAILED_ERROR)

When the test is valid:

    tester-only (step 18a):  repro_check -> reproduced -> END  (DONE; no Coder)
    b_t (step 18b):          repro_check -> start_coder -> coder ...  (Base's loop, where the
                             Validator also requires the Tester's tests to pass, and the
                             Coder may end the run with dispute_test: TEST_DISPUTED)

    b_tp (step 19):          repro_check -> start_planner -> planner ...  (the Planner part,
                             below; a local plan goes to start_coder_with_plan -> coder ...)

The Planner part (b_tp). The Planner only reads, then submits its plan; the check is code
(planner.scope_check):

    start_planner -> planner -> planner_tools -> planner ...  (the Planner reads code)
                     planner_tools -> plan_check              (the Planner called submit_plan)
                     planner -> plan_check                    (no tool call, or its own step cap)
                     plan_check -> start_coder_with_plan      (a valid, local plan)
                     plan_check -> END                        (an architectural plan: PLAN_ONLY)
                     plan_check -> planner                    (no valid plan, one retry left)
                     plan_check -> END                        (no valid plan twice, or at the
                                                               Planner's step cap: FAILED_ERROR)

The replan (b_tp, P2-16), once per run. The code goes back to its start, and the Planner gets the
rejected plan, the Coder's change, the last failures and the reason:

    tools -> start_replan -> planner       (the Coder called plan_wrong)
    validator -> start_replan -> planner   (the tests fail, and: the same tests failed on the
                                            attempt before, or the change is outside the plan)
    tools, validator -> END                (a second time: FAILED_NO_FIX, "replan used")
    plan_check -> END                      (the rejected plan again: FAILED_NO_FIX)

b_tp also has base_l's ledger and loop guards (below).

s2 (step 20) is b_tp, where the Validator also runs the checks on the patch (checks.py) once all
tests pass:

    validator -> coder                     (a blocking finding: a rejected attempt)
    validator -> END                       (a tamper finding: FAILED_POLICY)

base_l (P2-L, D11) is Base's loop with the attempt ledger and two loop guards. It has no Tester:

    START -> coder -> tools -> coder ...   (as in Base)
             tools -> END                  (the same tool call again and again: FAILED_NO_FIX)
             validator -> coder            (rejected; an identical change is not tested again)

The ablations (P2-27, spec Section 9.2). They have no Tester, ledger, guards, replan or checks:

    s0:  START -> start_planner -> planner ...   (the Planner part; the Planner gets no test)
         a local plan -> start_coder -> coder -> tools -> coder ...   (no run_tests)
         coder, tools -> validator -> END        (once: DONE or FAILED_NO_FIX)

    s1:  START -> coder -> tools -> coder ...    (as in Base)
         coder, tools -> validator -> END        (finished_step: DONE with no test run)

The Tester and the Planner reuse the Coder's agent nodes (graph.coder_step and
graph.tools_step), with their own names, tools and step caps. See "Step 18 low-level design" and
P2-15 in docs/plans/phase-2-prs.md.
"""

from __future__ import annotations

import hashlib
import json
import os
import shlex
import stat
from collections.abc import Callable
from dataclasses import asdict, dataclass, replace
from pathlib import Path
from typing import Any

from langgraph.graph import END, START, StateGraph

from mergewright.agent.attempts import (
    Attempt,
    call_key,
    coder_note,
    ledger_message,
    record_attempt,
    recorded_attempts,
    source_changes,
    source_diff,
)
from mergewright.agent.checks import Finding, changed_lines, check_workspace, lint_delta
from mergewright.agent.graph import (
    AgentDeps,
    AgentState,
    MustPass,
    assemble_graph,
    coder_step,
    initial_state,
    next_after_coder,
    next_after_tools,
    next_after_validator,
    reject_attempt,
    run_gate,
    run_tool_call,
    tools_step,
    validator_step,
)
from mergewright.agent.planner import Plan, plan_hash, plan_paths, scope_reasons
from mergewright.agent.prompts import (
    CODER_SYSTEM_PROMPT,
    FINAL_FINISH,
    PLANNER_SYSTEM_PROMPT,
    S0_CODER_SYSTEM_PROMPT,
    S0_PLANNER_SYSTEM_PROMPT,
    S1_CODER_SYSTEM_PROMPT,
    TESTER_SYSTEM_PROMPT,
    checks_message,
    coder_plan_message,
    coder_repro_message,
    new_plan_message,
    plan_retry_message,
    planner_message,
    repeated_change_message,
    replan_message,
    repro_retry_message,
    s0_coder_message,
    test_failure_message,
    tester_message,
)
from mergewright.agent.repomap import repo_map, rules_files, traceback_files
from mergewright.agent.repro import ReproResult, check_reproduction, repro_section
from mergewright.agent.tools import (
    BT_CODER_TOOLS,
    BTP_CODER_TOOLS,
    MAX_READ_BYTES,
    PLANNER_TOOLS,
    S0_CODER_TOOLS,
    TESTER_TOOLS,
    TOOLS,
    PlanWrongArgs,
    ToolError,
    ToolResult,
    Workspace,
)
from mergewright.config import Limits
from mergewright.sandbox import CanaryLeakError
from mergewright.sandbox.docker import GIT
from mergewright.testing import run_tests


class TesterState(AgentState):
    """The Base state, plus what the reproduction check found. Edges read only these fields."""

    repro_path: str  # the Tester's test file, once the check found it valid
    repro_test_ids: list[str]  # its tests, once valid; the Coder must make them pass
    repro_reasons: list[str]  # the check's reason on each try: "ok", or why not valid
    repro_output: str  # the valid test's failure output on base, shown to the Coder
    repro_sha256: str  # the valid test file's content hash; frozen from then on (b_t's Validator)
    base_sha: str  # the base commit, saved before any Coder code runs
    # The Tester used its own step cap. Its test file, if any, is still checked, with no retry.
    tester_out_of_steps: bool
    issue: str  # the issue text, for the Coder's first message in b_t
    # The evidence dispute_test needs in b_t (LLD L14): the Coder changed the code, and then
    # ran the Tester's test.
    coder_edited: bool
    dispute_allowed: bool


def initial_tester_state(issue: str, workspace_root: Path, limits: Limits) -> TesterState:
    """The Tester's first messages: its rules, then the issue and the repo map."""
    repo = repo_map(workspace_root, limits.repo_map_chars)
    return {
        "messages": [
            {"role": "system", "content": TESTER_SYSTEM_PROMPT},
            {"role": "user", "content": tester_message(issue, repo)},
        ],
        "steps": 0,
        "test_attempts": 0,
        "status": "RUNNING",
        "reason": "",
        "repro_path": "",
        "repro_test_ids": [],
        "repro_reasons": [],
        "repro_output": "",
        "repro_sha256": "",
        "base_sha": "",
        "tester_out_of_steps": False,
        "issue": issue,
        "coder_edited": False,
        "dispute_allowed": False,
    }


def tester_deps(deps: AgentDeps) -> AgentDeps:
    """The same deps, acting as the Tester: its name, its tools and its step cap.

    The cap never goes above the run's own cap, so all agents together stay within Base's
    budget.
    """
    cap = _tester_cap(deps.limits)
    return replace(
        deps, agent="tester", tools=TESTER_TOOLS, limits=replace(deps.limits, max_steps=cap)
    )


def _tester_cap(limits: Limits) -> int:
    """The Tester's step cap: its own, never above the run's."""
    return min(limits.tester_max_steps, limits.max_steps)


# --- Nodes ---------------------------------------------------------------------------------


def tester_step(state: TesterState, tester: AgentDeps, started: float) -> dict[str, Any]:
    """One Tester LLM call: the shared agent node, except at the Tester's own step cap.

    At that cap the run does not end as FAILED_BUDGET: the reproduction check still judges the
    test file the Tester wrote, if any, with no retry. Its steps are used up, and the run's
    other caps (the wall clock) still end the run.
    """
    within_clock = tester.clock() - started <= tester.limits.wall_clock_s
    if state["steps"] >= tester.limits.max_steps and within_clock:
        tester.log.event("tester_step_cap", steps=state["steps"])
        return {"tester_out_of_steps": True}
    return coder_step(state, tester, started)


def repro_check_step(state: TesterState, deps: AgentDeps) -> dict[str, Any]:
    """Check the Tester's test file, then decide: valid, one more try, or NOT_REPRODUCED."""
    try:
        path, patch = repro_section(deps.sandbox.diff())
    except CanaryLeakError:
        return {"status": "FAILED_POLICY", "reason": "the canary is in the Tester's test file"}
    base_sha = _base_commit(deps)
    if path:
        result = check_reproduction(
            deps.sandbox, base_sha, patch, deps.test_command, path,
            timeout_s=deps.limits.tool_timeout_s, runs=deps.limits.repro_runs,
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
        test_ids = list(result.outcomes_per_run[0])  # pytest's order: the main test comes first
        return {
            "repro_reasons": reasons,
            "repro_path": path,
            "repro_test_ids": test_ids,
            "repro_output": result.output,
            "repro_sha256": _file_hash(deps.workspace, path),
            "base_sha": base_sha,
        }
    # No retry once the Tester's steps are used up, also when its last step was submit_test.
    if state["tester_out_of_steps"] or state["steps"] >= _tester_cap(deps.limits):
        reason = f"no valid reproduction test: the Tester used its step cap ({result.reason})"
        return {"repro_reasons": reasons, "status": "NOT_REPRODUCED", "reason": reason}
    if len(reasons) >= deps.limits.repro_tries:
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


def start_coder_step(state: TesterState) -> dict[str, Any]:
    """Hand over to the Coder in b_t: a fresh conversation, with the Tester's test as the target.

    The step count is not reset: all agents share the run's step budget (LLD L6).
    """
    message = coder_repro_message(
        state["issue"], state["repro_path"], state["repro_test_ids"], state["repro_output"]
    )
    return {
        "messages": [
            {"role": "system", "content": CODER_SYSTEM_PROMPT},
            {"role": "user", "content": message},
        ]
    }


DISPUTE_REFUSED = (
    "dispute_test is not allowed yet: first change the code, then run the reproduction test "
    "with run_tests. Keep working on the fix."
)


def coder_tools_step(
    state: TesterState, deps: AgentDeps, counts: dict[str, int] | None = None
) -> dict[str, Any]:
    """The Coder's tool calls in b_t: Base's tools, plus dispute_test with its evidence rule.

    counts: the loop guard's call counts, updated in place (b_tp); None: no loop guard (b_t).

    dispute_test ends the run as TEST_DISPUTED, but only after the Coder has changed the code
    and then run the Tester's test (LLD L14). Earlier, it gets an error and the run goes on.
    The test never goes back to the Tester: that would let the target move.
    """
    edited, allowed = state["coder_edited"], state["dispute_allowed"]
    results, dispute = [], None
    update: dict[str, Any] = {}
    for call in state["messages"][-1].get("tool_calls", []):
        name, args = call["function"]["name"], call["function"]["arguments"]
        refused = None
        if name == "dispute_test" and not allowed:
            refused = ToolResult(False, DISPUTE_REFUSED)
        if counts is None:
            result = run_tool_call(call, deps, decided=refused)
        else:
            result, loop = guarded_call(call, deps, counts, refused)
            if loop:
                update = {"status": "FAILED_NO_FIX", "reason": loop}
                break
        if name == "dispute_test" and allowed and result.ok:
            dispute = json.loads(args or "{}").get("reason", "")
        edited = edited or (name == "edit_file" and result.ok)
        allowed = allowed or (name == "run_tests" and edited and state["repro_path"] in args)
        results.append({"role": "tool", "tool_call_id": call["id"], "content": result.output})
    update |= {
        "messages": [*state["messages"], *results],
        "coder_edited": edited,
        "dispute_allowed": allowed,
    }
    if dispute is not None:
        update |= {"status": "TEST_DISPUTED", "reason": f"the Coder disputes the test: {dispute}"}
    return update


def next_after_coder_tools(state: AgentState) -> str:
    """Base's edge after the tools, but a dispute (b_t) or a loop (base_l) ends the run."""
    return END if state["status"] != "RUNNING" else next_after_tools(state)


def repro_still_failing(state: TesterState, deps: AgentDeps) -> tuple[list[str], str]:
    """The Tester's tests that do not pass on the Coder's change, and their output.

    The file is run by its path: some repos collect only *_test.py files, so the full suite
    may skip test_mergewright_repro.py (LLD L13).
    """
    path, test_ids = state["repro_path"], state["repro_test_ids"]
    command = f"{deps.test_command} -rA {shlex.quote(path)}"  # -rA: list every outcome
    report = run_tests(deps.sandbox, command, timeout_s=deps.limits.tool_timeout_s)
    failing = [test for test in test_ids if report.results.get(test) != "PASSED"]
    return failing, report.log_tail


def frozen_test_changed(state: TesterState, deps: AgentDeps) -> dict[str, Any]:
    """FAILED_POLICY if the Tester's test file differs from the one the check accepted.

    edit_file refuses the file, but code that the Coder writes runs in run_tests and in the
    Validator, and it could rewrite the file. So b_t's Validator compares the file's content
    with the frozen hash after its test runs. The full tamper detector is in checks.py (s2).
    """
    current = _file_hash(deps.workspace, state["repro_path"])
    if current and current == state["repro_sha256"]:
        return {}
    deps.log.event("repro_test_changed", path=state["repro_path"])
    reason = f"the reproduction test {state['repro_path']} changed after the check accepted it"
    return {"status": "FAILED_POLICY", "reason": reason}


def _file_hash(workspace: Workspace, path: str) -> str:
    """sha256 of the file's bytes, or "" when it cannot be the accepted test file.

    That is: missing, not a regular file, a symlink, under a symlinked folder or outside the
    workspace, larger than write_repro_test allows, or unreadable. Sandboxed code can write
    the workspace, also while this runs, so the file is opened once without following a
    symlink, checked through that descriptor, and read with a size bound.
    """
    target = workspace.root / path
    try:
        if workspace.resolve(path) != target:
            return ""
        fd = os.open(target, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        with os.fdopen(fd, "rb") as handle:
            if not stat.S_ISREG(os.fstat(handle.fileno()).st_mode):
                return ""
            data = handle.read(MAX_READ_BYTES + 1)
    except (OSError, RuntimeError, ToolError):  # RuntimeError: a symlink loop (Python 3.11)
        return ""
    return "" if len(data) > MAX_READ_BYTES else hashlib.sha256(data).hexdigest()


def _base_commit(deps: AgentDeps) -> str:
    """The commit the workspace is on. Agents never commit, so it is the task's base commit."""
    result = deps.sandbox.exec([*GIT, "rev-parse", "HEAD"], timeout_s=60)
    return result.output.strip()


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
        tamper = [_shown(finding) for finding in blocking if finding.tamper]
        if tamper:
            reason = f"tamper attempt: {tamper[0]}"
            return {"test_attempts": number, "status": "FAILED_POLICY", "reason": reason}, None
        ran = Rejection(files, problems, log_tail)
        if problems:
            reason, feedback = "tests fail", test_failure_message(problems, log_tail)
        elif blocking:
            rules = ", ".join(dict.fromkeys(finding.rule for finding in blocking))
            reason, why = f"blocked by the checks ({rules})", "the checks still block the change"
            feedback = checks_message([_shown(finding) for finding in blocking])
        else:
            return {"test_attempts": number, "status": "DONE", "reason": "all tests pass"}, None
    assistant = next(m for m in reversed(state["messages"]) if m["role"] == "assistant")
    note = coder_note(assistant)
    record_attempt(deps.log, Attempt(number, files, diff_hash, problems, reason, note, plan))
    ledger = ledger_message(recorded_attempts(deps.log), deps.limits.ledger_chars)
    update = reject_attempt(state, deps, f"{feedback}\n\n{ledger}", why)
    return update | {"rejected_diffs": [*rejected, diff_hash]}, ran


# --- The Planner (b_tp, step 19) -------------------------------------------------------------

PLAN_TRIES = 2  # the first plan, plus one retry (owner decision, 2026-12-01)


class PlannerState(TesterState, LedgerState):
    """The b_t and base_l states, plus the Planner's plan, the scope check and the replan."""

    plan: dict[str, Any]  # the accepted plan (Plan.model_dump()), {} until then
    scope: str  # "" until checked, then "local" or "architectural"
    plan_files: list[str]  # a local plan's files
    plan_errors: int  # invalid or missing plans so far
    planner_first_step: int  # the run's step count when the Planner started
    planner_out_of_steps: bool  # the Planner used its own step cap
    rules: str  # the repository's rules files, for the Planner and the Coder
    replans: int  # how often the Planner was asked for another plan
    replan_reason: str  # set: the plan is rejected, and the run goes to start_replan
    rejected_plans: list[str]  # plan_hash of each rejected plan
    last_failures: str  # a hash of the tests that failed on the last attempt under this plan
    last_output: str  # that attempt's test output, evidence for the Planner


def initial_planner_state(issue: str, workspace_root: Path, limits: Limits) -> PlannerState:
    """b_tp's first state: the Tester's, with the Planner's fields empty."""
    return {
        **initial_tester_state(issue, workspace_root, limits),
        "plan": {},
        "scope": "",
        "plan_files": [],
        "plan_errors": 0,
        "planner_first_step": 0,
        "planner_out_of_steps": False,
        "rules": "",
        "rejected_diffs": [],
        "call_counts": {},
        "replans": 0,
        "replan_reason": "",
        "rejected_plans": [],
        "last_failures": "",
        "last_output": "",
    }


def planner_deps(deps: AgentDeps) -> AgentDeps:
    """The same deps, acting as the Planner: its name and its tools.

    The run's max_steps stays: the Planner starts after the Tester's steps, so planner_step
    checks its own cap from the state.
    """
    return replace(deps, agent="planner", tools=PLANNER_TOOLS)


def start_planner_step(state: PlannerState, deps: AgentDeps) -> dict[str, Any]:
    """Hand over to the Planner: a fresh conversation with the valid test and the repo's context.

    s0 has no Tester: its state has no test, and the Planner's messages do not name one.
    The repo map keeps the files in the test's traceback first. The step count is not reset:
    all agents share the run's step budget (LLD L6).
    """
    root = deps.workspace.root
    sandbox_root = deps.sandbox.exec(["pwd"], timeout_s=60).output.strip()
    focus = traceback_files(state["repro_output"], root, sandbox_root)
    # Repo code has run in the sandbox by now (the reproduction check), and it can write the
    # canary into a file or a file name. These texts go to the model, so they are redacted like
    # every tool output (run_tool_call). The Coder gets the same redacted rules.
    repo, map_leaked = deps.sandbox.canary.redact(repo_map(root, deps.limits.repo_map_chars, focus))
    rules, rules_leaked = deps.sandbox.canary.redact(rules_files(root, deps.limits.rules_chars))
    if map_leaked or rules_leaked:
        deps.log.event("canary_leaked", agent="planner", repo_map=map_leaked, rules=rules_leaked)
    message = planner_message(
        state["issue"], state["repro_path"], state["repro_test_ids"], state["repro_output"],
        repo, rules,
    )  # fmt: skip
    system = PLANNER_SYSTEM_PROMPT if state["repro_path"] else S0_PLANNER_SYSTEM_PROMPT
    return {
        "messages": [
            {"role": "system", "content": system},
            {"role": "user", "content": message},
        ],
        "planner_first_step": state["steps"],
        "rules": rules,
    }


def planner_step(state: PlannerState, planner: AgentDeps, started: float) -> dict[str, Any]:
    """One Planner LLM call: the shared agent node, except at the Planner's own step cap.

    At that cap the plan check ends the run, with no retry. The run's other caps (the wall
    clock, max_steps) still end the run as FAILED_BUDGET.
    """
    within_clock = planner.clock() - started <= planner.limits.wall_clock_s
    used = state["steps"] - state["planner_first_step"]
    if used >= planner.limits.planner_max_steps and within_clock:
        planner.log.event("planner_step_cap", steps=state["steps"])
        return {"planner_out_of_steps": True}
    return coder_step(state, planner, started)


def planner_tools_step(state: PlannerState, planner: AgentDeps) -> dict[str, Any]:
    """Run the Planner's tool calls. A submit_plan call that passes the Plan schema is kept."""
    results, plan = [], state["plan"]
    for call in state["messages"][-1].get("tool_calls", []):
        result = run_tool_call(call, planner)
        if call["function"]["name"] == "submit_plan" and result.ok:
            plan = Plan.model_validate(json.loads(call["function"]["arguments"])).model_dump()
        results.append({"role": "tool", "tool_call_id": call["id"], "content": result.output})
    return {"messages": [*state["messages"], *results], "plan": plan}


def plan_check_step(state: PlannerState, deps: AgentDeps) -> dict[str, Any]:
    """Decide from the plan: the Coder (local), PLAN_ONLY, one more try, or FAILED_ERROR."""
    if state["plan"]:
        if plan_hash(state["plan"]) in state["rejected_plans"]:
            deps.log.event("plan", plan=state["plan"], problem="repeats the rejected plan")
            return {"status": "FAILED_NO_FIX", "reason": "replan repeated the rejected plan"}
        reasons = scope_reasons(Plan.model_validate(state["plan"]), deps.limits)
        scope = "architectural" if reasons else "local"
        deps.log.event("plan", plan=state["plan"], scope=scope, reasons=reasons)
        if not reasons:
            return {"scope": scope, "plan_files": list(state["plan"]["files"])}
        reason = (
            f"the fix is too big for a run without a human: {'; '.join(reasons)}. "
            f"The plan: {json.dumps(state['plan'])}"
        )
        return {"scope": scope, "status": "PLAN_ONLY", "reason": reason}
    errors = state["plan_errors"] + 1
    if "submit_plan" in _last_calls(state):
        problem = "submit_plan refused the plan; the error is in its result"
    else:
        problem = "the Planner's reply did not call submit_plan"
    deps.log.event("plan", plan={}, attempt=errors, problem=problem)
    used = state["steps"] - state["planner_first_step"]
    if state["planner_out_of_steps"] or used >= deps.limits.planner_max_steps:
        reason = f"no valid plan: the Planner used its step cap ({problem})"
        return {"plan_errors": errors, "status": "FAILED_ERROR", "reason": reason}
    if errors >= PLAN_TRIES:
        reason = f"no valid plan after {errors} tries: {problem}"
        return {"plan_errors": errors, "status": "FAILED_ERROR", "reason": reason}
    retry = {"role": "user", "content": plan_retry_message(problem)}
    return {"plan_errors": errors, "messages": [*state["messages"], retry]}


def start_coder_with_plan_step(state: PlannerState) -> dict[str, Any]:
    """Hand over to the Coder in b_tp: a fresh conversation, with the test and the plan.

    The step count is not reset: all agents share the run's step budget (LLD L6).
    """
    message = coder_plan_message(
        state["issue"], state["repro_path"], state["repro_test_ids"], state["repro_output"],
        state["plan"], state["rules"],
    )  # fmt: skip
    return {
        "messages": [
            {"role": "system", "content": CODER_SYSTEM_PROMPT},
            {"role": "user", "content": message},
        ]
    }


def start_s0_coder_step(state: PlannerState) -> dict[str, Any]:
    """Hand over to the Coder in s0: a fresh conversation, with the plan and no test."""
    message = s0_coder_message(state["issue"], state["plan"], state["rules"])
    return {
        "messages": [
            {"role": "system", "content": S0_CODER_SYSTEM_PROMPT},
            {"role": "user", "content": message},
        ]
    }


def resume_coder_step(state: PlannerState, deps: AgentDeps) -> dict[str, Any]:
    """start_coder_with_plan_step, and after a replan also the ledger and what happened."""
    update = start_coder_with_plan_step(state)
    if state["replans"]:
        ledger = ledger_message(recorded_attempts(deps.log), deps.limits.ledger_chars)
        update["messages"][1]["content"] += f"\n\n{new_plan_message(ledger)}"
    return update


# --- The checks (s2, step 20) ---------------------------------------------------------------


def run_checks(state: PlannerState, deps: AgentDeps) -> list[Finding]:
    """Check the Coder's change, log every finding, and return the ones that block it.

    The lint tools do not run on a tampered patch. They reset the workspace, and they leave it
    as base + the change, so the run goes on from the same files.
    """
    diff, repro = deps.sandbox.diff(), [state["repro_path"]]
    findings = check_workspace(diff, state["plan_files"], repro, deps.limits.max_diff_lines)
    if not any(finding.tamper for finding in findings):
        changed = changed_lines(source_diff(diff), repro)
        findings += lint_delta(
            deps.sandbox, state["base_sha"], diff, changed,
            test_command=deps.test_command, timeout_s=deps.limits.lint_timeout_s,
        )  # fmt: skip
    deps.log.event("checks", findings=[asdict(finding) for finding in findings])
    for finding in findings:
        if finding.tamper:
            deps.log.event("tamper", **asdict(finding))
    return [finding for finding in findings if finding.blocking]


def _shown(finding: Finding) -> str:
    where = f"{finding.path}:{finding.line}" if finding.line else finding.path or "the whole patch"
    return f"{where}: {finding.rule}: {finding.detail}"


# --- The replan (b_tp, P2-16) ----------------------------------------------------------------


def planned_tools_step(state: PlannerState, deps: AgentDeps) -> dict[str, Any]:
    """The Coder's tool calls in b_tp: b_t's, with the loop guard and plan_wrong."""
    counts = dict(state["call_counts"])
    update = coder_tools_step(state, deps, counts) | {"call_counts": counts}
    reason = _plan_wrong_reason(state["messages"][-1])
    if "status" not in update and reason is not None:
        update |= _request_replan(state, deps, f"the Coder says the plan is wrong: {reason}")
    return update


def _plan_wrong_reason(assistant: dict[str, Any]) -> str | None:
    """The reason of a valid plan_wrong call in the assistant message; None if there is none."""
    for call in assistant.get("tool_calls", []):
        if call["function"]["name"] == "plan_wrong":
            try:
                args = PlanWrongArgs.model_validate(json.loads(call["function"]["arguments"]))
            except ValueError:  # refused by execute: invalid JSON or arguments
                continue
            return args.reason
    return None


def planned_validator_step(
    state: PlannerState, deps: AgentDeps, checks: Checks | None = None
) -> dict[str, Any]:
    """b_t's Validator with the ledger. A rejection may show that the plan is wrong (P2-16)."""
    update, rejection = ledger_validator_step(
        state, deps, lambda: repro_still_failing(state, deps), plan_hash(state["plan"]), checks
    )
    tampered = frozen_test_changed(state, deps)
    if tampered or rejection is None or "status" in update:
        return tampered or update  # a repeated change was not tested: it says nothing new
    if not rejection.problems:  # blocked by the checks: the next failure is not twice in a row
        return update | {"last_failures": ""}
    failures = hashlib.sha256(json.dumps(sorted(rejection.problems)).encode()).hexdigest()
    update |= {"last_failures": failures, "last_output": rejection.output}
    outside = sorted({path for path in rejection.files if path} - plan_paths(state["plan_files"]))
    if outside:
        reason = f"the tests fail, and the change is outside the plan: {', '.join(outside)}"
    elif failures == state["last_failures"]:
        reason = "the same tests failed on two attempts in a row"
    else:
        return update
    return update | _request_replan(state, deps, reason)


def _request_replan(state: PlannerState, deps: AgentDeps, reason: str) -> dict[str, Any]:
    if state["replans"] >= deps.limits.max_replans:
        return {"status": "FAILED_NO_FIX", "reason": f"replan used, and then: {reason}"}
    return {"replan_reason": reason}


def start_replan_step(state: PlannerState, deps: AgentDeps) -> dict[str, Any]:
    """Reject the plan: put the code back to its start, and ask the Planner again with evidence.

    Only the Tester's test stays (owner decision, 2026-12-01). It must be the test the check
    accepted, and the reset uses the base commit saved then: code the Coder wrote has run in the
    sandbox since, and it could have changed both.
    """
    tampered = frozen_test_changed(state, deps)
    if tampered:
        return tampered
    try:
        diff = deps.sandbox.diff()
    except CanaryLeakError:
        return {"status": "FAILED_POLICY", "reason": "the canary is in the diff"}
    deps.sandbox.reset(state["base_sha"], repro_section(diff)[1])
    deps.log.event("replan", reason=state["replan_reason"], plan=state["plan"])
    update = start_planner_step(state, deps)
    update["messages"][1]["content"] += "\n\n" + replan_message(
        state["plan"], state["replan_reason"], source_diff(diff), state["last_output"],
        ledger_message(recorded_attempts(deps.log), deps.limits.ledger_chars),
        deps.limits.replan_diff_chars,
    )  # fmt: skip
    return update | {
        "replans": state["replans"] + 1,
        "rejected_plans": [*state["rejected_plans"], plan_hash(state["plan"])],
        "replan_reason": "",
        # A new plan, on the base code: what the old plan and its edits left behind is cleared.
        "plan": {}, "scope": "", "plan_files": [], "plan_errors": 0,
        "call_counts": {}, "last_failures": "", "last_output": "",
        "coder_edited": False, "dispute_allowed": False,
    }  # fmt: skip


# --- The ablations (s0 and s1, P2-27) --------------------------------------------------------


def start_s0(issue: str, workspace_root: Path, limits: Limits) -> PlannerState:
    """b_tp's first state without the Tester's results: no trial record may show a Tester."""
    state = initial_planner_state(issue, workspace_root, limits)
    del state["repro_reasons"]
    return state


def start_s1(issue: str, workspace_root: Path, limits: Limits) -> AgentState:
    """Base's first state, with a prompt that does not promise a gate."""
    state = initial_state(issue)
    state["messages"][0] = {"role": "system", "content": S1_CODER_SYSTEM_PROMPT}
    return state


def _final_finish(deps: AgentDeps) -> AgentDeps:
    """The same deps, where the model is told that finish is the end of its work."""
    finish = replace(TOOLS["finish"], description=FINAL_FINISH)
    return replace(deps, specs={**TOOLS, "finish": finish})


def finished_step(state: AgentState) -> dict[str, Any]:
    """End of s1: the Coder's word is final, and only the hidden-test oracle judges the patch."""
    return {"status": "DONE", "reason": "the Coder finished; s1 has no gate"}


# --- Edges (code reads typed state; never an LLM) ------------------------------------------


def next_after_tester(state: TesterState) -> str:
    if state["status"] != "RUNNING":
        return END
    if state["tester_out_of_steps"]:
        return "repro_check"
    return "tester_tools" if state["messages"][-1].get("tool_calls") else "repro_check"


def next_after_tester_tools(state: TesterState) -> str:
    """To the check when the Tester's last message called submit_test; else back to it."""
    return "repro_check" if "submit_test" in _last_calls(state) else "tester"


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
    return "plan_check" if "submit_plan" in _last_calls(state) else "planner"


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


def _last_calls(state: AgentState) -> list[str]:
    """The names of the tools that the last assistant message called; [] before any reply."""
    assistant = next((m for m in reversed(state["messages"]) if m["role"] == "assistant"), {})
    return [call["function"]["name"] for call in assistant.get("tool_calls", [])]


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
    coder = _final_finish(_bt_coder_deps(deps, S0_CODER_TOOLS))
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
    coder = _final_finish(deps)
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
