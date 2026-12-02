"""The Tester part: its state and nodes, the reproduction check, and the Coder of b_t."""

from __future__ import annotations

import hashlib
import json
import os
import shlex
import stat
from dataclasses import replace
from pathlib import Path
from typing import Any

from mergewright.agent.graph import (
    AgentDeps,
    AgentState,
    coder_step,
    run_tool_call,
)
from mergewright.agent.pipeline.ledger import guarded_call
from mergewright.agent.prompts import (
    CODER_SYSTEM_PROMPT,
    TESTER_SYSTEM_PROMPT,
    coder_repro_message,
    repro_retry_message,
    tester_message,
)
from mergewright.agent.repomap import repo_map
from mergewright.agent.repro import ReproResult, check_reproduction, repro_section
from mergewright.agent.tools import (
    MAX_READ_BYTES,
    TESTER_TOOLS,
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
    with the frozen hash after its test runs. The full tamper detector is in checks/ (s2).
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


def last_calls(state: AgentState) -> list[str]:
    """The names of the tools that the last assistant message called; [] before any reply."""
    assistant = next((m for m in reversed(state["messages"]) if m["role"] == "assistant"), {})
    return [call["function"]["name"] for call in assistant.get("tool_calls", [])]
