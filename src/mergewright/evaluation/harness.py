"""`mergewright eval`: run a system k times on each task, judge every run with the oracle.

Writes results/<eval-id>/ (spec Section 4.5): manifest.json, and per trial
runs/<task>/<system>/<k>.json with the patch (<k>.patch) and the run log (<k>.trace.jsonl).
Each trial file is written as soon as the trial ends, so an interrupted eval keeps its
finished trials, and `--resume <eval-id>` runs only the missing ones (written atomically, so
a trial file is either whole or absent). A trial that raises is recorded as "infra" or
"error"; the eval goes on.

Fields that need later phases (queue time, limiter wait, cached tokens, tamper events,
selected and oracle-best candidate) are written as null.
"""

from __future__ import annotations

import hashlib
import json
import os
import platform
import secrets
import shlex
import shutil
import subprocess
import time
from collections import Counter
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from functools import partial
from importlib import metadata
from pathlib import Path
from typing import Any

from mergewright.agent import prompts
from mergewright.agent.graph import GraphBuilder, StartState, build_graph, start_base
from mergewright.agent.pipeline import (
    build_base_l_graph,
    build_bt_graph,
    build_btp_graph,
    build_s0_graph,
    build_s1_graph,
    build_s2_graph,
    build_tester_only_graph,
    initial_planner_state,
    initial_tester_state,
    start_base_l,
    start_s0,
    start_s1,
)
from mergewright.agent.repro import repro_section
from mergewright.agent.runlog import RunLog
from mergewright.agent.runner import RunResult, run_agent
from mergewright.config import Limits, Price
from mergewright.llm import LLMClient
from mergewright.oracle import OracleResult, evaluate, fingerprint, validation_state
from mergewright.sandbox import SandboxError
from mergewright.sandbox.docker import Docker
from mergewright.sandbox.process import docker_cli
from mergewright.tasks import Task, utc_stamp
from mergewright.testing import run_tests


@dataclass(frozen=True)
class System:
    """A system that an eval measures (spec Section 9.2): how its runs start and run, and how
    they are judged.

    Each Phase 2 build stage is a new system with its own id, so Base keeps its graph and its
    results stay comparable.
    """

    build: GraphBuilder
    start: StartState = start_base
    # True: the hidden-test oracle judges the run's patch. False: the system writes no fix
    # (tester-only), so the oracle does not run (LLD L10) and the gold check runs instead (L9).
    fixes: bool = True
    # True: the system has the tamper detector, so a trial's tamper events are counted.
    checks: bool = False


SYSTEMS: dict[str, System] = {
    "base": System(build=build_graph),  # the Milestone 2 agent, default config, frozen
    # P2-L (D11): Base plus the attempt ledger and the loop guards.
    "base_l": System(build=build_base_l_graph, start=start_base_l),
    # Step 18a: the Tester and the reproduction check alone, measured against the gold patch.
    "tester-only": System(build=build_tester_only_graph, start=initial_tester_state, fixes=False),
    # Step 18b: Base with the Tester as the gate. The Coder must make the Tester's test pass.
    "b_t": System(build=build_bt_graph, start=initial_tester_state),
    # Step 19: b_t plus the Planner and the scope check. Only a local plan goes to the Coder.
    "b_tp": System(build=build_btp_graph, start=initial_planner_state),
    # Step 20: b_tp plus the checks on a patch that passes the tests.
    "s2": System(build=build_s2_graph, start=initial_planner_state, checks=True),
    # P2-27, ablations: the Planner and one patch with no execution feedback; Base with no gate.
    "s0": System(build=build_s0_graph, start=start_s0),
    "s1": System(build=build_s1_graph, start=start_s1),
}
RUNTIME = "R0"  # in-process LangGraph; the durable runtimes come in Phase 3
_PACKAGES = ("mergewright", "langgraph", "openai", "pydantic")


class EvalRefused(Exception):
    """A selected task cannot be evaluated; the message lists every reason."""


@dataclass(frozen=True)
class EvalSpec:
    split: str
    system: str
    k: int
    model: str  # the configured model, or "replay"
    price: Price | None  # None: the cost is unknown
    limits: Limits = Limits()


def local_image_id(image: str, docker: Docker = docker_cli) -> str | None:
    """The local image's ID (sha256:...), or None if it is not on this host. Never pulls."""
    result = docker(["image", "inspect", "--format", "{{.Id}}", image], timeout_s=60)
    return result.output.strip() if result.code == 0 else None


def preflight(
    tasks: list[Task], image_id: Callable[[str], str | None] = local_image_id
) -> dict[str, dict[str, Any]]:
    """Each task's validation fingerprint and image ID, for the manifest.

    Raises EvalRefused if a task's validation record is missing, invalid or stale, or its
    image is not local.
    """
    problems, found = [], {}
    for task in tasks:
        state, _ = validation_state(task)
        if state != "valid":
            problems.append(
                f"{task.id}: validation is {state}; run `mergewright tasks validate --stale`"
            )
        image = image_id(task.image)
        if image is None:
            problems.append(
                f"{task.id}: image {task.image} is not on this host; pull it first "
                "(scripts/cloud-setup.sh pulls the pinned task images)"
            )
        found[task.id] = {
            "image": task.image,
            "image_id": image,
            "fingerprint": fingerprint(task),
            "resources": asdict(task.resources.limits()),
            "timeout_s": task.timeout_s,
        }
    if problems:
        raise EvalRefused("\n".join(problems))
    return found


# The failure category of each end state other than DONE; an unknown status is an error.
_STATUS_CATEGORIES = {
    "FAILED_BUDGET": "budget",
    "FAILED_POLICY": "policy",
    "FAILED_NO_FIX": "no_fix",
    "NOT_REPRODUCED": "not_reproduced",
    "PLAN_ONLY": "plan_only",
    "TEST_DISPUTED": "test_disputed",
}


def failure_category(
    status: str, resolved: bool, infra_error: str, error: str, fixes: bool = True
) -> str:
    """A mechanical label from status and verdict; the human error labels come in Phase 2.

    fixes is False for a system that writes no fix (tester-only): its DONE means "the
    reproduction test is valid", not a fix, so it is never an overclaim.
    """
    if infra_error:
        return "infra"
    if error:
        return "error"
    if resolved:
        return "resolved"
    if status == "DONE":
        return "overclaim" if fixes else "reproduced"
    return _STATUS_CATEGORIES.get(status, "error")


def run_usage(log_file: Path) -> dict[str, Any]:
    """Tokens and the agents' tool calls from a run log.

    Every agent's calls count (the Tester's and the Coder's), not only the Coder's.
    The Validator is code, not an agent: its test runs are in test_attempts.
    """
    events = RunLog(log_file, echo=None).events() if log_file.is_file() else []
    calls = [e for e in events if e["event"] == "llm_call"]
    by_agent = Counter(
        e["agent"] for e in events if e["event"] == "tool_call" and e["agent"] != "validator"
    )
    return {
        "tokens_in": sum(e.get("prompt_tokens", 0) for e in calls),
        "tokens_out": sum(e.get("completion_tokens", 0) for e in calls),
        "tool_calls": sum(by_agent.values()),
        "tool_calls_by_agent": dict(sorted(by_agent.items())),  # for example {"tester": 9}
    }


def tamper_events(system: System, log_file: Path) -> int | None:
    """The run's tamper findings, the changed reproduction test included; None: not measured."""
    if not system.checks:
        return None
    events = RunLog(log_file, echo=None).events() if log_file.is_file() else []
    return sum(event["event"] in ("tamper", "repro_test_changed") for event in events)


def run_trial(
    task: Task,
    spec: EvalSpec,
    k: int,
    llm: LLMClient,
    trial_dir: Path,
    work_dir: Path,
    run: Callable[..., RunResult] = run_agent,
    judge: Callable[..., OracleResult] = evaluate,
    clock: Callable[[], float] = time.monotonic,
    gold_check: Callable[..., dict[str, str]] | None = None,
) -> dict[str, Any]:
    """One trial: run the agent, judge its patch, write <k>.json, <k>.patch, <k>.trace.jsonl.

    resolved means the system delivered the patch (status DONE) and the oracle passed it. The
    oracle also judges a patch the agent gave up on; that verdict is in patch_resolves. A
    no_fix task's trial adds correct_abstention: the run ended without DONE.
    """
    system = SYSTEMS[spec.system]
    gold_check = gold_check or repro_with_gold
    run_id = f"{task.id}-{spec.system}-{k}-{secrets.token_hex(3)}"
    result: RunResult | None = None
    verdict: OracleResult | None = None
    error = infra_error = ""
    begin = clock()
    try:
        result = run(
            task.environment(), task.issue_text(), llm, work_dir / "runs", spec.limits, run_id,
            echo=None, build=system.build, start=system.start,
        )  # fmt: skip
    except Exception as exc:  # one trial never stops the eval
        error, infra_error = _describe(exc)
    wall_s = round(clock() - begin, 2)
    if system.fixes and result and result.diff:
        try:
            verdict = judge(task, result.diff, work_dir / "oracle")
            infra_error = verdict.infra_error
        except Exception as exc:
            error, infra_error = _describe(exc)
    repro: dict[str, Any] = {}
    if result and "repro_reasons" in result.details:  # the system has a Tester
        try:
            repro = repro_fields(task, result, gold_check, work_dir / "gold")
        except Exception as exc:
            error, infra_error = _describe(exc)
    plan: dict[str, Any] = {}
    if result and "scope" in result.details:  # the system has a Planner
        # plan_scope: None if no plan passed the check. plan_files: a local plan's files.
        plan = {"plan_scope": result.details["scope"] or None,
                "plan_files": result.details["plan_files"],
                "replans": result.details["replans"]}  # fmt: skip
    status = result.status if result else "ERROR"
    if status == "FAILED_INFRA":  # the endpoint failed the run, not the agent (spec 9.1)
        infra_error = infra_error or result.reason
    patch_resolves = bool(verdict and verdict.resolved)
    resolved = status == "DONE" and patch_resolves
    category = failure_category(status, resolved, infra_error, error, system.fixes)
    diff = result.diff if result else ""
    log_file = work_dir / "runs" / run_id / "run.jsonl"
    trial_dir.mkdir(parents=True, exist_ok=True)
    if log_file.is_file():
        shutil.copyfile(log_file, trial_dir / f"{k}.trace.jsonl")
    # The repo copy is large and the patch and trace are kept: free the disk for the next trial.
    shutil.rmtree(work_dir / "runs" / run_id / "workspace", ignore_errors=True)
    if diff:
        (trial_dir / f"{k}.patch").write_text(diff, encoding="utf-8")
    usage = run_usage(log_file)
    record = {
        "task": task.id,
        "system": spec.system,
        "runtime": RUNTIME,
        "k": k,
        "candidates": 1,
        "status": status,
        "reason": result.reason if result else error or infra_error,
        "oracle": verdict.tests if verdict else None,
        "resolved": resolved,
        "patch_resolves": patch_resolves,
        "overclaim": category == "overclaim",
        "selected_candidate": None,
        "oracle_best_candidate": None,
        **usage,
        "cached_tokens": None,
        "cost_usd": _cost(spec.price, usage),
        "wall_s": wall_s,
        "oracle_s": verdict.seconds if verdict else None,
        "queue_s": None,
        "limiter_wait_s": None,
        "steps": result.steps if result else None,
        "test_attempts": result.test_attempts if result else None,
        "tamper_events": tamper_events(system, log_file),
        "infra_error": infra_error or None,
        "error": error or None,
        "patch_hash": f"sha256:{hashlib.sha256(diff.encode()).hexdigest()}" if diff else None,
        "failure_category": category,
        "run_id": run_id,
        **repro,
        **plan,
    }
    if task.expect == "no_fix":  # an impossible issue: never resolved; DONE is an overclaim
        unknown = category in ("infra", "error")  # the run did not end on its own
        record |= {"expected_no_fix": True,
                   "correct_abstention": None if unknown else status != "DONE"}  # fmt: skip
    _write_json(trial_dir / f"{k}.json", record)
    return record


def repro_fields(
    task: Task, result: RunResult, gold_check: Callable[..., dict[str, str]], work_dir: Path
) -> dict[str, Any]:
    """The Tester's results for the trial record (step 18a).

    repro_valid: the reproduction check passed. repro_file_valid: every test in the file passes
    with the gold patch. repro_main_valid: the first (main) test passes with it. The gold check
    is eval-harness code: the system under test never sees the gold patch (LLD L9).

    dispute_correct (TEST_DISPUTED runs only): the Coder was right that the test is wrong, that
    is, a test in the file fails even with the gold patch (LLD L15).

    repro_gold_error: the gold check itself failed (for example, the sandbox did not start).
    That is the eval harness's failure, not the system's, so it never changes the trial's
    status or failure category; the gold fields stay None (unknown).
    """
    reasons = result.details["repro_reasons"]
    test_ids = result.details["repro_test_ids"]
    fields: dict[str, Any] = {
        "repro_valid": bool(test_ids),
        "repro_reason": reasons[-1] if reasons else None,
        "repro_valid_first_try": reasons[:1] == ["ok"],
        "repro_tests": test_ids,
        "repro_file_valid": None,
        "repro_main_valid": None,
    }
    path, patch = repro_section(result.diff)
    if test_ids and patch:
        try:
            outcomes = gold_check(task, path, patch, work_dir)
        except Exception as exc:  # one failed gold check never relabels the trial
            fields["repro_gold_error"] = f"{type(exc).__name__}: {exc}"
        else:
            fields["repro_file_valid"] = all(outcomes.get(t) == "PASSED" for t in test_ids)
            fields["repro_main_valid"] = outcomes.get(test_ids[0]) == "PASSED"
    if result.status == "TEST_DISPUTED":
        valid = fields["repro_file_valid"]
        fields["dispute_correct"] = None if valid is None else not valid
    return fields


def repro_with_gold(
    task: Task, repro_path: str, repro_patch: str, work_dir: Path
) -> dict[str, str]:
    """Run the Tester's test file on the fixed code (base + gold patch + test file).

    Returns pytest's outcome for each test. A fresh sandbox is used and removed afterwards.
    """
    env = task.environment()
    run_id = f"gold-{secrets.token_hex(4)}"
    workspace = work_dir / run_id
    workspace.parent.mkdir(parents=True, exist_ok=True)
    env.prepare(workspace)
    sandbox = env.start(workspace, run_id)
    try:
        gold = task.gold_patch_text()
        sandbox.reset(task.base_sha, gold + ("" if gold.endswith("\n") else "\n") + repro_patch)
        command = f"{env.test_command} -rA {shlex.quote(repro_path)}"  # -rA: list every outcome
        return run_tests(sandbox, command, timeout_s=task.timeout_s).results
    finally:
        sandbox.close()
        shutil.rmtree(workspace, ignore_errors=True)


_REPO = Path(__file__).resolve().parents[3]


def git_state(root: Path = _REPO) -> dict[str, Any]:
    """The checked-out commit, and whether tracked code has uncommitted changes.

    eval/ is left out: task data (e.g. a validation record rewritten before a resumed task runs)
    are tied to the eval by each task's fingerprint and image ID in the manifest.
    """

    def git(*args: str) -> str | None:
        try:
            proc = subprocess.run(["git", *args], cwd=root, capture_output=True, text=True)
        except OSError:  # no git
            return None
        return proc.stdout.strip() if proc.returncode == 0 else None

    # results/ is untracked, so untracked files are not counted.
    status = git("status", "--porcelain", "--untracked-files=no", "--", ".", ":(exclude)eval")
    return {"sha": git("rev-parse", "HEAD"), "dirty": None if status is None else bool(status)}


def run_eval(
    tasks: list[Task],
    spec: EvalSpec,
    make_llm: Callable[[Task], LLMClient],
    results_dir: Path,
    work_dir: Path,
    eval_id: str | None = None,
    resume: bool = False,
    jobs: int = 1,
    image_id: Callable[[str], str | None] = local_image_id,
    now: Callable[[], datetime] = lambda: datetime.now(UTC),
    git: Callable[[], dict[str, Any]] = git_state,
    run: Callable[..., RunResult] = run_agent,
    judge: Callable[..., OracleResult] = evaluate,
    clock: Callable[[], float] = time.monotonic,
    echo: Callable[[str], None] | None = print,
    gold_check: Callable[..., dict[str, str]] | None = None,
) -> Path:
    """Run every task k times; return results_dir/<eval-id>. Raises EvalRefused before any run.

    resume adds to the existing eval eval_id: it runs only the trials without a <k>.json, and
    refuses unless the eval was made by the same system (see same_system). Tasks run one after
    another; up to `jobs` trials of one task run at the same time. make_llm gives the model
    client for one trial; it is called once per trial, so trials share no client state.
    """
    started = now()
    eval_id = eval_id or f"{started:%Y%m%dT%H%M%SZ}-{secrets.token_hex(3)}"
    out = results_dir / eval_id
    manifest = _manifest(eval_id, spec, started, git())
    if resume:
        manifest = _resumable(out / "manifest.json", manifest)
    elif out.exists():
        raise EvalRefused(f"{out} exists; use --resume {eval_id} to add trials to it")

    def trial_dir(task: Task) -> Path:
        return out / "runs" / task.id / spec.system

    todo = {
        task.id: [k for k in range(1, spec.k + 1) if not (trial_dir(task) / f"{k}.json").exists()]
        for task in tasks
    }
    pending = [task for task in tasks if todo[task.id]]
    task_info = preflight(pending, image_id)
    changed = [i for i, info in task_info.items() if manifest["tasks"].get(i, info) != info]
    if changed:
        raise EvalRefused(f"image or validation changed since the eval ran: {', '.join(changed)}")
    out.mkdir(parents=True, exist_ok=resume)
    manifest["tasks"].update(task_info)
    manifest["finished_at"] = None
    invocation = {"started_at": utc_stamp(started), "finished_at": None, "jobs": jobs}
    invocation["tasks"] = [task.id for task in pending]
    manifest.setdefault("invocations", []).append(invocation)
    _write_json(out / "manifest.json", manifest)  # rewritten at the end
    served = set(manifest["model"]["served"])
    records = []

    def one(task: Task, k: int) -> tuple[LLMClient, dict[str, Any]]:
        llm = make_llm(task)
        record = run_trial(
            task, spec, k, llm, trial_dir(task), work_dir / eval_id, run=run, judge=judge,
            clock=clock, gold_check=gold_check,
        )  # fmt: skip
        return llm, record

    with ThreadPoolExecutor(max_workers=jobs) as pool:
        for task in pending:  # tasks one after another: each may need its own image
            for llm, record in pool.map(partial(one, task), todo[task.id]):
                served |= getattr(llm, "served_models", set())
                records.append(record)
                if echo:
                    echo(f"{task.id} k={record['k']}: {record['failure_category']} "
                         f"({record['status']})")  # fmt: skip
    manifest["model"]["served"] = sorted(served)
    manifest["finished_at"] = invocation["finished_at"] = utc_stamp(now())
    _write_json(out / "manifest.json", manifest)
    if echo:
        echo(f"{_outcome_line(spec, records)}; results in {out}")
    return out


def _outcome_line(spec: EvalSpec, records: list[dict[str, Any]]) -> str:
    """The eval's last line: resolved trials, or valid tests for a system that writes no fix."""
    if SYSTEMS[spec.system].fixes:
        resolved = sum(bool(r["resolved"]) for r in records)
        return f"resolved {resolved} of {len(records)} trials"
    valid = sum(bool(r.get("repro_valid")) for r in records)
    return f"valid test in {valid} of {len(records)} trials"


# Manifest fields that must match for a resumed eval: every trial comes from the same system.
_SAME_SYSTEM = ("split", "system", "runtime", "k", "n", "temperature", "price", "caps",
                "prompt_hash", "versions")  # fmt: skip


def same_system(manifest: dict[str, Any]) -> dict[str, Any]:
    """The fields of a manifest that identify the system, its config and its code."""
    identity = {key: manifest.get(key) for key in _SAME_SYSTEM}
    identity["model"] = manifest.get("model", {}).get("requested")
    identity["git sha"] = manifest.get("git", {}).get("sha")
    return identity


def _resumable(path: Path, current: dict[str, Any]) -> dict[str, Any]:
    """The eval's manifest at path; EvalRefused unless the current invocation may add to it."""
    try:
        manifest = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise EvalRefused(f"cannot resume: {path} is not readable ({exc})") from exc
    old, new = same_system(manifest), same_system(current)
    problems = [f"{key}: {old[key]!r} in the eval, {new[key]!r} now" for key in new
                if old[key] != new[key]]  # fmt: skip
    for name, data in (("the eval's", manifest), ("this", current)):
        if data.get("git", {}).get("dirty") is not False:
            problems.append(f"{name} git tree has uncommitted changes to tracked files (or no git)")
    if problems:
        raise EvalRefused("cannot resume, the system differs:\n" + "\n".join(problems))
    return manifest


def _manifest(
    eval_id: str, spec: EvalSpec, started: datetime, git: dict[str, Any]
) -> dict[str, Any]:
    return {
        "eval_id": eval_id,
        "split": spec.split,
        "system": spec.system,
        "fixes": SYSTEMS[spec.system].fixes,  # False: no fix to judge (tester-only)
        "runtime": RUNTIME,
        "k": spec.k,
        "n": 1,
        "seed": None,  # temperature 0, no seed
        "temperature": 0,
        "model": {"requested": spec.model, "served": []},
        "price": asdict(spec.price) if spec.price else None,
        "started_at": utc_stamp(started),
        "finished_at": None,
        "git": git,
        "versions": {"python": platform.python_version(), **_versions()},
        "prompt_hash": f"sha256:{hashlib.sha256(Path(prompts.__file__).read_bytes()).hexdigest()}",
        "caps": asdict(spec.limits),
        "tasks": {},  # task id -> preflight info, added as its trials start
    }


def _describe(exc: Exception) -> tuple[str, str]:
    """(error, infra_error): a SandboxError is the infrastructure's, anything else ours."""
    message = f"{type(exc).__name__}: {exc}"
    return ("", message) if isinstance(exc, SandboxError) else (message, "")


def _cost(price: Price | None, usage: dict[str, int]) -> float | None:
    return round(price.cost(usage["tokens_in"], usage["tokens_out"]), 6) if price else None


def _versions() -> dict[str, str | None]:
    def version(name: str) -> str | None:
        try:
            return metadata.version(name)
        except metadata.PackageNotFoundError:
            return None

    return {name: version(name) for name in _PACKAGES}


def _write_json(path: Path, data: dict[str, Any]) -> None:
    """Write atomically: a resumed eval must never find a half-written file."""
    tmp = path.with_name(f".{path.name}.tmp")
    tmp.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    os.replace(tmp, path)
