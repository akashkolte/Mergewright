"""Demo service: a GitHub issue labelled `mergewright` becomes an approved pull request.

A run that waits for approval is saved to <runs dir>/<run-id>/pending.json (its trigger, base
commit, diff and diff hash) and restore() loads it again after a restart, so a restart does not
lose a run that waits for `/approve`. The file is removed once a decision counts. A run still
in progress (clone, agent) is lost by a crash, and so is the dedupe set of delivery ids. A
waiting run has no expiry: it waits until a decision arrives.

Flow (spec Section 7.1, steps 3 to 8): the label starts a run (one active run per
owner/repo#issue); the service clones the default branch, posts the status comment, runs the
agent on a copy of the clone, and posts the diff with approval instructions. `/approve` from a
login on the allow-list that also has write access on the repo commits the stored diff (checked
against its sha256) on branch mergewright/<run-id>, pushes only that branch (never forced),
opens the PR and edits the comment with its link. `/reject <reason>` ends the run. A decision
that is refused (wrong user, no write access, no run waiting) is only logged: the comment is
not changed, so an outsider cannot change it either. Every decision, counted or not, adds one
line to the gate log (<runs dir>/gate.jsonl): when, who, what they asked and what happened.

The token reaches git only through the environment (GIT_CONFIG_* with an http.extraHeader),
never in argv or a URL, and never enters the sandbox: the agent works on a copy of the clone
without .git.
"""

from __future__ import annotations

import base64
import hashlib
import json
import os
import subprocess
import threading
import uuid
from collections.abc import Callable, Mapping
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from mergewright.agent.runner import RunResult, run_agent
from mergewright.environments import DEFAULT_IMAGE, LocalRepo
from mergewright.github.client import (
    AWAITING_APPROVAL,
    COMMENT_LIMIT,
    WRITE_PERMISSIONS,
    GitHub,
    branch_name,
    escape_mentions,
    marker,
    status_body,
)
from mergewright.github.webhook import Decision, Trigger, parse_event, verify_signature
from mergewright.llm import LLMClient
from mergewright.sandbox.docker import GIT

RUNNING, APPROVED, REJECTED, PR_OPENED = "RUNNING", "APPROVED", "REJECTED", "PR_OPENED"
FAILED, FAILED_POLICY, TEST_DISPUTED = "FAILED", "FAILED_POLICY", "TEST_DISPUTED"
ACTIVE = frozenset({RUNNING, AWAITING_APPROVAL, APPROVED})
BOT_IDENTITY = [
    "-c",
    "user.name=mergewright",
    "-c",
    "user.email=mergewright@users.noreply.github.com",
]
MAX_BODY_BYTES = 5 * 1024 * 1024
PENDING_FILE = "pending.json"  # in <runs dir>/<run-id>/: a run that waits for approval

# git(args after `git`, cwd, extra env) -> stdout; raises on a non-zero exit.
Git = Callable[[list[str], Path, Mapping[str, str]], str]
RunAgent = Callable[..., RunResult]
Submit = Callable[[Callable[[], None]], None]


class GitError(Exception):
    pass


def run_git(args: list[str], cwd: Path, env: Mapping[str, str]) -> str:
    proc = subprocess.run(
        [*GIT, *args], cwd=cwd, env={**os.environ, **env}, capture_output=True, text=True
    )
    if proc.returncode != 0:
        raise GitError(f"git {args[0]} failed: {proc.stderr.strip()[-500:]}")
    return proc.stdout


def git_auth_env(token: str) -> dict[str, str]:
    """git config through the environment: the token is in no argv, URL or file."""
    basic = base64.b64encode(f"x-access-token:{token}".encode()).decode()
    return {
        "GIT_CONFIG_COUNT": "1",
        "GIT_CONFIG_KEY_0": "http.extraHeader",
        "GIT_CONFIG_VALUE_0": f"Authorization: Basic {basic}",
        "GIT_TERMINAL_PROMPT": "0",
    }


def _start_thread(work: Callable[[], None]) -> None:
    threading.Thread(target=work, daemon=True).start()


@dataclass
class Run:
    run_id: str
    trigger: Trigger
    state: str = RUNNING
    clone: Path | None = None
    base_sha: str = ""
    diff: str = ""
    diff_sha256: str = ""
    reason: str = ""  # the agent's rationale


class DemoService:
    def __init__(
        self,
        github: GitHub,
        git: Git,
        workdir: Path,
        approvers: frozenset[str],
        token: str,
        make_llm: Callable[[], LLMClient],
        run_agent_fn: RunAgent = run_agent,
        image: str = DEFAULT_IMAGE,
        submit: Submit = _start_thread,
        new_run_id: Callable[[], str] = lambda: uuid.uuid4().hex[:8],
        log: Callable[[str], None] = print,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        self._github, self._git, self._workdir = github, git, workdir
        self._approvers = frozenset(a.lower() for a in approvers)
        self._token, self._auth = token, git_auth_env(token)
        self._make_llm, self._run_agent, self._image = make_llm, run_agent_fn, image
        self._submit, self._new_run_id, self._log = submit, new_run_id, log
        self._clock, self.gate_log = clock, workdir / "gate.jsonl"
        self._lock = threading.Lock()
        self._gate_lock = threading.Lock()  # own lock: _gate is also called under _lock
        self._deliveries: set[str] = set()
        self.runs: dict[str, Run] = {}  # key owner/repo#issue -> latest run

    def handle(self, event: str, delivery: str | None, payload: dict) -> None:
        """Take one webhook delivery. Quick: the work runs through submit."""
        with self._lock:
            if delivery and delivery in self._deliveries:
                self._log(f"duplicate delivery {delivery}: ignored")
                return
            if delivery:
                self._deliveries.add(delivery)
        item = parse_event(event, payload)
        if isinstance(item, Trigger):
            self._start(item)
        elif isinstance(item, Decision):
            self._submit(lambda: self._decide(item))

    def restore(self) -> int:
        """Load the runs that wait for approval from their pending.json files; return how many.

        Call it once, before the server starts. A file that cannot be read, or whose clone is
        gone, is logged and skipped: that run cannot be approved, and its issue can be labelled
        again.
        """
        restored = 0
        for path in sorted(self._workdir.glob(f"*/{PENDING_FILE}")):
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
                run = Run(
                    data["run_id"], Trigger(**data["trigger"]), AWAITING_APPROVAL,
                    path.parent / "clone", data["base_sha"], data["diff"],
                    data["diff_sha256"], data["reason"],
                )  # fmt: skip
            except (OSError, ValueError, KeyError, TypeError) as exc:
                self._log(f"{path}: not restored: {type(exc).__name__}: {exc}")
                continue
            if run.run_id != path.parent.name or not run.clone or not run.clone.is_dir():
                self._log(f"{path}: not restored: the run id or the clone does not match")
                continue
            key = f"{run.trigger.repo}#{run.trigger.issue}"
            with self._lock:
                self.runs[key] = run
            restored += 1
            self._log(f"{key}: run {run.run_id} restored; it awaits approval")
        return restored

    # --- trigger -----------------------------------------------------------------------------

    def _start(self, trigger: Trigger) -> None:
        key = f"{trigger.repo}#{trigger.issue}"
        with self._lock:
            active = self.runs.get(key)
            if active and active.state in ACTIVE:
                self._log(f"{key}: run {active.run_id} is still {active.state}; trigger ignored")
                return
            run = Run(self._new_run_id(), trigger)
            self.runs[key] = run
        self._log(f"{key}: run {run.run_id} started")
        self._submit(lambda: self._guarded(run, self._execute))

    def _execute(self, run: Run) -> None:
        trigger = run.trigger
        run_dir = self._workdir / run.run_id
        run_dir.mkdir(parents=True)
        run.clone = run_dir / "clone"
        url = f"https://github.com/{trigger.repo}.git"
        branch = trigger.default_branch
        self._git(["clone", "-q", "--branch", branch, url, str(run.clone)], run_dir, self._auth)
        run.base_sha = self._git(["rev-parse", "HEAD"], run.clone, {}).strip()
        self._post(run, RUNNING, f"Working on `{branch}` at `{run.base_sha[:12]}`.")
        result = self._run_agent(
            LocalRepo(run.clone, image=self._image),
            f"# {trigger.title}\n\n{trigger.body}",
            self._make_llm(),
            self._workdir,
            run_id=run.run_id,
            echo=self._log,
        )
        if result.status == TEST_DISPUTED and result.diff.strip():
            self._finish_disputed(run, result.reason, result.diff)
        elif result.status != "DONE":
            self._finish(run, result.status, result.reason)
        elif not result.diff.strip():
            self._finish(run, FAILED, "The agent finished without changing any file.")
        else:
            digest = hashlib.sha256(result.diff.encode()).hexdigest()
            reason = f"{result.reason}\n\nDiff sha256: `{digest}`"
            body = status_body(run.run_id, AWAITING_APPROVAL, reason, result.diff)
            if len(body) > COMMENT_LIMIT:
                self._finish(run, FAILED_POLICY, "The diff is over GitHub's comment size limit.")
                return
            run.diff, run.diff_sha256, run.reason = result.diff, digest, result.reason
            self._github.post_comment(trigger.repo, trigger.issue, run.run_id, body)
            self._save_pending(run)
            run.state = AWAITING_APPROVAL  # only now: nobody can approve a diff not yet posted

    # --- decision ----------------------------------------------------------------------------

    def _decide(self, decision: Decision) -> None:
        key = f"{decision.repo}#{decision.issue}"
        run = self.runs.get(key)
        if run is None or run.state != AWAITING_APPROVAL:
            return self._gate(decision, run, "ignored", "no run awaits approval")
        if decision.user.lower() not in self._approvers:
            return self._gate(decision, run, "refused", "not in MERGEWRIGHT_APPROVERS")
        permission = self._github.permission(decision.repo, decision.user)
        if permission not in WRITE_PERMISSIONS:
            return self._gate(decision, run, "refused", f"has {permission} access, not write")
        with self._lock:  # two decisions at once: only the first one acts
            if run.state != AWAITING_APPROVAL:
                return self._gate(decision, run, "ignored", "another decision came first")
            run.state = APPROVED if decision.approve else REJECTED
            self._pending_path(run.run_id).unlink(missing_ok=True)  # decided: not restored
        self._gate(decision, run, run.state.lower(), decision.reason or "")
        if decision.approve:
            self._guarded(run, self._open_pr)
        else:
            why = f": {decision.reason}" if decision.reason else "."
            self._post(run, REJECTED, f"Rejected by {decision.user}{why}", run.diff)

    def _gate(self, decision: Decision, run: Run | None, outcome: str, why: str) -> None:
        """Append one decision to the gate log and print it: who, when, what and the result."""
        entry = {
            "time": self._clock().isoformat(timespec="seconds"),
            "repo": decision.repo,
            "issue": decision.issue,
            "run_id": run.run_id if run else None,
            "user": decision.user,
            "decision": "approve" if decision.approve else "reject",
            "outcome": outcome,  # approved, rejected, refused or ignored
            "why": why,
        }
        line = json.dumps(entry)
        with self._gate_lock:
            self.gate_log.parent.mkdir(parents=True, exist_ok=True)
            with self.gate_log.open("a", encoding="utf-8") as f:
                f.write(line + "\n")
        self._log(f"gate: {line}")

    def _open_pr(self, run: Run) -> None:
        if hashlib.sha256(run.diff.encode()).hexdigest() != run.diff_sha256:
            self._finish(run, FAILED_POLICY, "The diff does not match the approved hash.")
            return
        trigger, branch = run.trigger, branch_name(run.run_id)
        patch = self._workdir / run.run_id / "approved.diff"
        patch.write_text(run.diff, encoding="utf-8")
        message = f"Mergewright: {trigger.title}\n\nFixes #{trigger.issue}"
        for args, env in (
            (["checkout", "-q", "-b", branch, run.base_sha], {}),
            (["apply", "--index", str(patch)], {}),
            ([*BOT_IDENTITY, "-c", "commit.gpgsign=false", "commit", "-q", "--no-verify",
              "-m", message], {}),
            (["push", "-q", "origin", f"refs/heads/{branch}:refs/heads/{branch}"], self._auth),
        ):  # fmt: skip
            self._git(args, run.clone, env)
        body = (
            f"Fixes #{trigger.issue}\n\nMergewright run `{run.run_id}`, approved on the issue."
            f"\n\n{escape_mentions(run.reason)}\n\n{marker(run.run_id)}"
        )
        _, url = self._github.open_pr(
            trigger.repo, run.run_id, trigger.default_branch, f"Mergewright: {trigger.title}", body
        )
        run.state = PR_OPENED
        self._log(f"{trigger.repo}#{trigger.issue}: run {run.run_id} opened {url}")
        try:
            self._post(run, PR_OPENED, "Approved; the pull request is open.", run.diff, url)
        except Exception as exc:  # noqa: BLE001 - the PR exists: the run did not fail
            reason = self._redact(f"{type(exc).__name__}: {exc}")
            self._log(f"run {run.run_id}: the status comment failed: {reason}")

    # --- helpers -----------------------------------------------------------------------------

    def _pending_path(self, run_id: str) -> Path:
        return self._workdir / run_id / PENDING_FILE

    def _save_pending(self, run: Run) -> None:
        """Write the waiting run to disk in one step (a temporary file, then a rename)."""
        data = {
            "run_id": run.run_id, "trigger": asdict(run.trigger), "base_sha": run.base_sha,
            "diff": run.diff, "diff_sha256": run.diff_sha256, "reason": run.reason,
        }  # fmt: skip
        path = self._pending_path(run.run_id)
        temporary = path.with_suffix(".tmp")
        temporary.write_text(json.dumps(data), encoding="utf-8")
        temporary.replace(path)

    def _post(
        self, run: Run, status: str, reason: str, diff: str = "", pr_url: str | None = None
    ) -> None:
        body = status_body(run.run_id, status, reason, diff, pr_url)
        self._github.post_comment(run.trigger.repo, run.trigger.issue, run.run_id, body)

    def _finish(self, run: Run, status: str, reason: str, diff: str = "") -> None:
        run.state = status
        self._post(run, status, reason, diff)
        self._log(f"{run.trigger.repo}#{run.trigger.issue}: run {run.run_id} {status}: {reason}")

    def _finish_disputed(self, run: Run, reason: str, diff: str) -> None:
        """TEST_DISPUTED: show the Coder's change for information, so a maintainer who fixes the
        test does not have to find the fix again. It cannot be approved: the run never waits, and
        the change did not pass the Validator. The runner has already withheld a diff with the
        canary in it."""
        note = (
            "The change below is for information only and cannot be approved: it did not pass "
            "the checks, because a test must change first. Fix the test, then run again."
        )
        if len(status_body(run.run_id, TEST_DISPUTED, f"{reason}\n\n{note}", diff)) > COMMENT_LIMIT:
            diff, note = "", "The change is not shown: it is over GitHub's comment size limit."
        self._finish(run, TEST_DISPUTED, f"{reason}\n\n{note}", diff)

    def _guarded(self, run: Run, step: Callable[[Run], None]) -> None:
        """Run a step; on any error, end the run as FAILED and say so on the issue."""
        try:
            step(run)
        except Exception as exc:  # noqa: BLE001 - the demo must report every failure
            reason = self._redact(f"{type(exc).__name__}: {exc}")
            run.state = FAILED
            self._log(f"run {run.run_id} failed: {reason}")
            try:
                self._post(run, FAILED, reason)
            except Exception as post_exc:  # noqa: BLE001
                self._log(f"run {run.run_id}: the status comment failed too: {post_exc}")

    def _redact(self, text: str) -> str:
        for secret in (self._token, self._auth["GIT_CONFIG_VALUE_0"]):
            text = text.replace(secret, "***")
        return text


def make_server(service: DemoService, secret: bytes, host: str, port: int) -> ThreadingHTTPServer:
    """POST /webhooks/github (HMAC-checked, 202 before the work starts) and GET /healthz."""

    class Handler(BaseHTTPRequestHandler):
        def _reply(self, code: int, text: str) -> None:
            data = (text + "\n").encode()
            self.send_response(code)
            self.send_header("Content-Type", "text/plain; charset=utf-8")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def do_GET(self) -> None:  # noqa: N802 - the stdlib's name
            self._reply(200, "ok") if self.path == "/healthz" else self._reply(404, "not found")

        def do_POST(self) -> None:  # noqa: N802
            if self.path != "/webhooks/github":
                return self._reply(404, "not found")
            try:
                length = int(self.headers.get("Content-Length") or "0")
            except ValueError:
                return self._reply(400, "bad Content-Length")
            if length < 0:  # read(-1) would read without a limit
                return self._reply(400, "bad Content-Length")
            if length > MAX_BODY_BYTES:
                return self._reply(413, "body too large")
            body = self.rfile.read(length)
            if not verify_signature(secret, body, self.headers.get("X-Hub-Signature-256")):
                return self._reply(401, "bad signature")
            try:
                payload = json.loads(body)
            except ValueError:
                return self._reply(400, "bad JSON")
            if not isinstance(payload, dict):
                return self._reply(400, "bad JSON")
            self._reply(202, "accepted")
            service.handle(
                self.headers.get("X-GitHub-Event") or "",
                self.headers.get("X-GitHub-Delivery"),
                payload,
            )

    return ThreadingHTTPServer((host, port), Handler)
