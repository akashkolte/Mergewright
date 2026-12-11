"""The Planner part, the checks on the patch (s2), the replan and the s0/s1 ablations."""

from __future__ import annotations

import hashlib
import json
from dataclasses import asdict, replace
from pathlib import Path
from typing import Any

from mergewright.agent.attempts import (
    ledger_message,
    recorded_attempts,
    source_diff,
)
from mergewright.agent.checks import Finding, changed_lines, check_workspace, lint_delta
from mergewright.agent.graph import (
    AgentDeps,
    AgentState,
    coder_step,
    initial_state,
    run_tool_call,
)
from mergewright.agent.pipeline.ledger import Checks, LedgerState, ledger_validator_step
from mergewright.agent.pipeline.tester import (
    TesterState,
    coder_tools_step,
    frozen_test_changed,
    initial_tester_state,
    last_calls,
    repro_still_failing,
)
from mergewright.agent.planner import Plan, plan_hash, plan_paths, scope_reasons
from mergewright.agent.prompts import (
    CODER_SYSTEM_PROMPT,
    FINAL_FINISH,
    PLANNER_SYSTEM_PROMPT,
    S0_CODER_SYSTEM_PROMPT,
    S0_PLANNER_SYSTEM_PROMPT,
    S1_CODER_SYSTEM_PROMPT,
    coder_plan_message,
    new_plan_message,
    plan_retry_message,
    planner_last_step_message,
    planner_message,
    replan_message,
    s0_coder_message,
)
from mergewright.agent.repomap import repo_map, rules_files, traceback_files
from mergewright.agent.repro import repro_section
from mergewright.agent.tools import (
    PLANNER_TOOLS,
    TOOLS,
    PlanWrongArgs,
)
from mergewright.config import Limits
from mergewright.sandbox import CanaryLeakError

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
        repo, rules, deps.limits.planner_max_steps,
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
    """One Planner LLM call: the shared agent node, except near the Planner's own step cap.

    On its last step the Planner is told so and offered only submit_plan, so that it plans from
    what it has read instead of reading on. At the cap the plan check ends the run, with no
    retry. The run's other caps (the wall clock, max_steps) still end the run as FAILED_BUDGET.
    """
    within_clock = planner.clock() - started <= planner.limits.wall_clock_s
    used = state["steps"] - state["planner_first_step"]
    if used >= planner.limits.planner_max_steps and within_clock:
        planner.log.event("planner_step_cap", steps=state["steps"])
        return {"planner_out_of_steps": True}
    if used == planner.limits.planner_max_steps - 1:
        last = {"role": "user", "content": planner_last_step_message()}
        state = {**state, "messages": [*state["messages"], last]}
        return coder_step(state, replace(planner, tools=("submit_plan",)), started)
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
    if "submit_plan" in last_calls(state):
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


def final_finish(deps: AgentDeps) -> AgentDeps:
    """The same deps, where the model is told that finish is the end of its work."""
    finish = replace(TOOLS["finish"], description=FINAL_FINISH)
    return replace(deps, specs={**TOOLS, "finish": finish})


def finished_step(state: AgentState) -> dict[str, Any]:
    """End of s1: the Coder's word is final, and only the hidden-test oracle judges the patch."""
    return {"status": "DONE", "reason": "the Coder finished; s1 has no gate"}
