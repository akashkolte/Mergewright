import base64
import hashlib
import hmac
import json
import threading
from datetime import UTC, datetime
from http.client import HTTPConnection
from pathlib import Path

import httpx
import pytest

from mergewright.agent.runner import RunResult
from mergewright.environments import LocalRepo
from mergewright.github.client import GitHub, marker
from mergewright.github.service import MAX_BODY_BYTES, DemoService, make_server
from tests.fakes import FakeGitHub

TOKEN = "ghp-test-token"
DIFF = "diff --git a/calc.py b/calc.py\n--- a/calc.py\n+++ b/calc.py\n@@ -1 +1 @@\n-a\n+b\n"
REPO = {"full_name": "octo/demo", "default_branch": "main"}
ISSUE = {"number": 7, "title": "median is wrong", "body": "even lengths"}
LABELED = {
    "action": "labeled",
    "label": {"name": "mergewright"},
    "issue": ISSUE,
    "repository": REPO,
}


def said(login: str, text: str) -> dict:
    user = {"login": login, "type": "User"}
    return {"action": "created", "issue": ISSUE, "comment": {"body": text, "user": user},
            "repository": REPO}  # fmt: skip


class FakeGit:
    """Records git calls; clone makes the folder, rev-parse answers a fixed SHA."""

    def __init__(self) -> None:
        self.calls: list[tuple[list[str], dict]] = []

    def __call__(self, args: list[str], cwd: Path, env) -> str:
        self.calls.append((list(args), dict(env)))
        if args[0] == "clone":
            Path(args[-1]).mkdir()
        return "abc123def4567890\n" if args[0] == "rev-parse" else ""

    def pushes(self) -> list[list[str]]:
        return [args for args, _ in self.calls if "push" in args]


class FakeAgent:
    def __init__(self, status: str = "DONE", diff: str = DIFF) -> None:
        self.status, self.diff = status, diff
        self.calls: list[tuple] = []

    def __call__(self, env, issue, llm, runs_dir, run_id, echo) -> RunResult:
        self.calls.append((env, issue))
        return RunResult(run_id, self.status, "the gate passed", 3, 1, runs_dir / run_id, self.diff)


def make_service(tmp_path: Path, fake: FakeGitHub, git: FakeGit, agent: FakeAgent, log=None):
    return DemoService(
        GitHub(TOKEN, http=fake.client(), api=FakeGitHub.API), git, tmp_path, frozenset({"Alice"}),
        TOKEN, make_llm=lambda: None, run_agent_fn=agent, submit=lambda work: work(),
        new_run_id=lambda: "r1", log=log or (lambda line: None),
        clock=lambda: datetime(2026, 12, 2, 17, 30, tzinfo=UTC),
    )  # fmt: skip


@pytest.fixture
def world(tmp_path: Path):
    fake = FakeGitHub(permissions={"alice": "write", "bob": "write"})
    git, agent = FakeGit(), FakeAgent()
    return make_service(tmp_path, fake, git, agent), fake, git, agent


def status_comment(fake: FakeGitHub) -> str:
    (comment,) = fake.issue_comments(7)
    return comment["body"]


def test_label_then_approve_opens_one_pr_from_the_run_branch_only(world, tmp_path):
    service, fake, git, agent = world

    service.handle("issues", "d1", LABELED)

    (env, issue), = agent.calls  # fmt: skip
    assert env == LocalRepo(tmp_path / "r1" / "clone") and issue.startswith("# median is wrong")
    assert "AWAITING_APPROVAL" in status_comment(fake) and DIFF in status_comment(fake)
    clone_args, clone_env = git.calls[0]
    assert TOKEN not in " ".join(clone_args) and "github.com/octo/demo.git" in clone_args[-2]
    basic = base64.b64encode(f"x-access-token:{TOKEN}".encode()).decode()
    assert clone_env["GIT_CONFIG_VALUE_0"] == f"Authorization: Basic {basic}"

    service.handle("issue_comment", "d2", said("bob", "/approve"))  # write access, not listed
    assert git.pushes() == [] and fake.pulls == []

    service.handle("issue_comment", "d3", said("alice", "/approve"))

    assert git.pushes() == [
        ["push", "-q", "origin", "refs/heads/mergewright/r1:refs/heads/mergewright/r1"]
    ]
    assert not any("--force" in args or "-f" in args for args, _ in git.calls)
    (pr,) = fake.pulls
    assert pr["head"] == "mergewright/r1" and pr["base"] == "main" and pr["draft"] is True
    assert "Fixes #7" in pr["body"] and marker("r1") in pr["body"]
    assert (tmp_path / "r1" / "approved.diff").read_text() == DIFF
    body = status_comment(fake)  # still exactly one comment
    assert "PR_OPENED" in body and pr["html_url"] in body
    assert service.runs["octo/demo#7"].state == "PR_OPENED"


def test_the_gate_log_records_every_decision_with_who_when_and_the_outcome(world):
    service, fake, _, _ = world
    service.handle("issue_comment", "d0", said("alice", "/approve"))  # no run yet
    service.handle("issues", "d1", LABELED)

    service.handle("issue_comment", "d2", said("bob", "/approve"))  # write access, not listed
    service.handle("issue_comment", "d3", said("alice", "/approve"))
    service.handle("issue_comment", "d4", said("alice", "/reject too late"))

    lines = service.gate_log.read_text().splitlines()
    entries = [json.loads(line) for line in lines]
    assert [(e["user"], e["decision"], e["outcome"]) for e in entries] == [
        ("alice", "approve", "ignored"),
        ("bob", "approve", "refused"),
        ("alice", "approve", "approved"),
        ("alice", "reject", "ignored"),
    ]
    assert entries[1]["why"] == "not in MERGEWRIGHT_APPROVERS"
    assert entries[2] == {
        "time": "2026-12-02T17:30:00+00:00", "repo": "octo/demo", "issue": 7, "run_id": "r1",
        "user": "alice", "decision": "approve", "outcome": "approved", "why": "",
    }  # fmt: skip
    assert len(fake.pulls) == 1


def test_a_restart_restores_a_run_that_awaits_approval(world, tmp_path):
    service, fake, git, agent = world
    service.handle("issues", "d1", LABELED)
    pending = tmp_path / "r1" / "pending.json"
    assert json.loads(pending.read_text())["diff"] == DIFF

    restarted = make_service(tmp_path, fake, git, agent)  # a new process: nothing in memory
    assert restarted.restore() == 1
    restarted.handle("issues", "d2", LABELED)  # the restored run is active: no second run
    restarted.handle("issue_comment", "d3", said("alice", "/approve"))

    assert len(agent.calls) == 1
    (pr,) = fake.pulls
    assert pr["head"] == "mergewright/r1"
    assert (tmp_path / "r1" / "approved.diff").read_text() == DIFF
    assert not pending.exists()  # decided: a later restart does not restore it again
    assert make_service(tmp_path, fake, git, agent).restore() == 0


def test_a_decided_or_unreadable_run_is_not_restored(world, tmp_path):
    service, fake, git, agent = world
    service.handle("issues", "d1", LABELED)
    service.handle("issue_comment", "d2", said("alice", "/reject not a bug"))
    (tmp_path / "r2" / "clone").mkdir(parents=True)
    (tmp_path / "r2" / "pending.json").write_text("{not json")
    lines: list[str] = []

    restarted = make_service(tmp_path, fake, git, agent, log=lines.append)

    assert restarted.restore() == 0 and restarted.runs == {}
    assert any("r2" in line and "not restored" in line for line in lines)


def test_duplicate_delivery_and_trigger_while_active_are_ignored(world):
    service, fake, git, agent = world

    service.handle("issues", "d1", LABELED)
    service.handle("issues", "d1", LABELED)  # same delivery id
    service.handle("issues", "d2", LABELED)  # new delivery, but the run awaits approval

    assert len(agent.calls) == 1 and len(fake.issue_comments(7)) == 1


def test_reject_ends_the_run_without_a_push(world):
    service, fake, git, _ = world
    service.handle("issues", "d1", LABELED)

    service.handle("issue_comment", "d2", said("alice", "/reject too broad"))
    service.handle("issue_comment", "d3", said("alice", "/approve"))  # too late

    assert git.pushes() == [] and fake.pulls == []
    assert "REJECTED" in status_comment(fake) and "too broad" in status_comment(fake)


def test_failed_run_reports_its_status_and_asks_for_no_approval(world):
    service, fake, git, agent = world
    agent.status, agent.diff = "FAILED_TESTS", ""

    service.handle("issues", "d1", LABELED)
    service.handle("issue_comment", "d2", said("alice", "/approve"))

    body = status_comment(fake)
    assert "FAILED_TESTS" in body and "/approve" not in body
    assert git.pushes() == [] and fake.pulls == []


def test_a_disputed_run_shows_its_diff_but_cannot_be_approved(world):
    service, fake, git, agent = world
    agent.status = "TEST_DISPUTED"

    service.handle("issues", "d1", LABELED)
    service.handle("issue_comment", "d2", said("alice", "/approve"))

    body = status_comment(fake)
    assert "TEST_DISPUTED" in body and DIFF.strip() in body
    assert "for information" in body and "Reply `/approve`" not in body
    assert git.pushes() == [] and fake.pulls == []


@pytest.mark.parametrize("status", ["NOT_REPRODUCED", "PLAN_ONLY", "FAILED_BUDGET"])
def test_other_end_states_show_no_diff(world, status):
    service, fake, _, agent = world
    agent.status = status

    service.handle("issues", "d1", LABELED)

    assert DIFF.strip() not in status_comment(fake)


def test_approve_counts_only_after_the_diff_comment_is_written(world, monkeypatch):
    service, fake, git, _ = world
    post = service._github.post_comment

    def approve_while_posting(repo, issue, run_id, body):
        if "AWAITING_APPROVAL" in body:
            service.handle("issue_comment", "early", said("alice", "/approve"))
            assert git.pushes() == []  # nobody has seen the diff yet
        return post(repo, issue, run_id, body)

    monkeypatch.setattr(service._github, "post_comment", approve_while_posting)
    service.handle("issues", "d1", LABELED)

    assert git.pushes() == [] and fake.pulls == []
    service.handle("issue_comment", "d2", said("alice", "/approve"))
    assert len(fake.pulls) == 1


def test_a_failed_last_comment_does_not_turn_an_open_pr_into_a_failure(world, monkeypatch):
    service, fake, _, _ = world
    service.handle("issues", "d1", LABELED)

    def down(*args):
        raise RuntimeError("GitHub is down")

    monkeypatch.setattr(service._github, "post_comment", down)
    service.handle("issue_comment", "d2", said("alice", "/approve"))

    assert len(fake.pulls) == 1
    assert service.runs["octo/demo#7"].state == "PR_OPENED"


def test_an_error_fails_the_run_without_leaking_the_token(world):
    service, fake, git, agent = world

    def boom(*args, **kwargs):
        raise RuntimeError(f"auth header {TOKEN} rejected")

    service._run_agent = boom
    service.handle("issues", "d1", LABELED)

    body = status_comment(fake)
    assert "FAILED" in body and TOKEN not in body


def status_for_length(port: int, value: str) -> int:
    """The answer to a POST with this Content-Length and no body (httpx refuses to send -1)."""
    connection = HTTPConnection("127.0.0.1", port, timeout=5)
    try:
        connection.putrequest("POST", "/webhooks/github")
        connection.putheader("Content-Length", value)
        connection.endheaders()
        return connection.getresponse().status
    finally:
        connection.close()


def test_http_endpoint_checks_the_signature_and_answers_202(tmp_path):
    seen: list[tuple] = []

    class Recorder:
        def handle(self, event, delivery, payload):
            seen.append((event, delivery, payload))

    server = make_server(Recorder(), b"s3cret", "127.0.0.1", 0)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{server.server_port}"
    body = json.dumps(LABELED).encode()
    signature = "sha256=" + hmac.new(b"s3cret", body, hashlib.sha256).hexdigest()
    headers = {"X-GitHub-Event": "issues", "X-GitHub-Delivery": "d1"}
    try:
        with httpx.Client(base_url=base) as client:
            bad = client.post("/webhooks/github", content=body, headers=headers)
            good = client.post(
                "/webhooks/github", content=body,
                headers={**headers, "X-Hub-Signature-256": signature},
            )  # fmt: skip
            health = client.get("/healthz")
            other = client.get("/nope")
        lengths = [
            status_for_length(server.server_port, value)
            for value in ("-1", "many", str(MAX_BODY_BYTES + 1))
        ]
    finally:
        server.shutdown()
        server.server_close()

    assert (bad.status_code, good.status_code, health.status_code, other.status_code) == (
        401, 202, 200, 404,
    )  # fmt: skip
    assert lengths == [400, 400, 413]
    assert seen == [("issues", "d1", LABELED)]
