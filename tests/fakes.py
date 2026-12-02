"""Shared test helpers. Test code only: never used to run untrusted code.

LocalSandbox runs commands as host subprocesses in the workspace, so graph and runner tests
get real pytest results on the trusted fixture repos without Docker; its reset() and diff() run
git on the host as DockerSandbox does in the container. ScriptedSandbox returns
pre-set results and records every command, for unit tests of run_tests. FakeGitHub is an
in-memory GitHub REST API behind httpx.MockTransport (comments, PRs, permissions). The spectree-64
fixture constants, make_task and mark_valid build task directories; has_image gates the
Docker tests.
"""

from __future__ import annotations

import json
import re
import shutil
import subprocess
import sys
from pathlib import Path

import httpx

from mergewright.config import LiveSettings
from mergewright.oracle import VALIDATION_FILE, fingerprint
from mergewright.sandbox import Canary, CanaryLeakError, ExecResult, SandboxError
from mergewright.sandbox.docker import GIT
from mergewright.tasks import Task, import_swe_rebench

SETTINGS = LiveSettings("zai-org/GLM-5.2", "http://llm.example.test/v1", "placeholder")
ROW_FILE = Path(__file__).parent / "data" / "swe_rebench" / "0b01001001__spectree-64.json"
TASK_ID = "0b01001001__spectree-64"
DIGEST = "sha256:918c24cdc06282801eca6134c44d0521eceb98e395d2916c660ec92a0df75efd"
SPECTREE = "swerebench/sweb.eval.x86_64.0b01001001_1776_spectree-64"


def has_image(image: str) -> bool:
    """True when the docker CLI is on PATH and the image is present locally."""
    if shutil.which("docker") is None:
        return False
    probe = subprocess.run(["docker", "image", "inspect", image], capture_output=True)
    return probe.returncode == 0


def make_task(tasks_dir: Path, task_id: str) -> Task:
    """The spectree fixture row imported as a dev task under another id."""
    row = {**json.loads(ROW_FILE.read_text()), "instance_id": task_id}
    return Task.load(import_swe_rebench(row, tasks_dir, "dev", lambda image: DIGEST))


def make_no_fix_task(tasks_dir: Path, task_id: str) -> Task:
    """make_task as an impossible issue: expect no_fix, no F2P tests, an empty gold patch."""
    task = make_task(tasks_dir, task_id)
    data = {**json.loads((task.path / "task.json").read_text()), "expect": "no_fix", "f2p": []}
    (task.path / "task.json").write_text(json.dumps(data))
    (task.path / task.gold_patch).write_text("")
    return Task.load(task.path)


def mark_valid(task: Task, valid: bool = True) -> None:
    record = {"valid": valid, "fingerprint": fingerprint(task), "validated_at": "x"}
    (task.path / VALIDATION_FILE).write_text(json.dumps(record))


class LocalSandbox:
    def __init__(self, root: Path, canary: Canary | None = None) -> None:
        self.root = root
        self.canary = canary or Canary.new()
        self.closed = False
        self.commands: list[list[str]] = []
        self._base: str | None = None
        # The venv's python first, so `python -m pytest` finds pytest; no other host env, so the
        # host's git config (e.g. diff.noprefix) does not change the diff either.
        self._env = {"PATH": f"{Path(sys.executable).parent}:/usr/bin:/bin", "HOME": str(root)}

    def exec(self, argv: list[str], timeout_s: float) -> ExecResult:
        if self.closed:
            raise SandboxError("sandbox is closed")
        self.commands.append(list(argv))
        try:
            proc = subprocess.run(
                argv,
                cwd=self.root,
                env=self._env,
                capture_output=True,
                text=True,
                timeout=timeout_s,
            )
        except subprocess.TimeoutExpired:
            return ExecResult(124, "", True)
        output, leaked = self.canary.redact(proc.stdout + proc.stderr)
        return ExecResult(proc.returncode, output, False, canary_leaked=leaked)

    def reset(self, base_sha: str, patch: str) -> None:
        self._git("checkout", "--force", "--detach", base_sha)
        self._git("clean", "-ffdq")
        if patch:
            self._git("apply", "--whitespace=nowarn", input=patch)
        self._base = base_sha

    def diff(self) -> str:
        if self._base is None:
            raise SandboxError("diff() needs a reset() first, to know the base commit")
        self._git("add", "-A")
        diff = self._git("diff", "--cached", "--binary", self._base)
        if self.canary.found_in(diff):
            raise CanaryLeakError("the canary is in the diff; it must never leave the sandbox")
        return diff

    def _git(self, *args: str, input: str | None = None) -> str:
        proc = subprocess.run(
            [*GIT, *args], cwd=self.root, env=self._env, input=input, capture_output=True, text=True
        )
        if proc.returncode != 0:
            raise SandboxError(f"git {args[0]} failed: {proc.stderr.strip()[-1000:]}")
        return proc.stdout

    def close(self) -> None:
        self.closed = True


class ScriptedSandbox:
    """Answers each exec with the next pre-set result; records commands and resets."""

    def __init__(self, results: list[ExecResult], diff: str = "") -> None:
        self.canary = Canary.new()
        self.results = list(results)
        self.commands: list[list[str]] = []
        self.resets: list[tuple[str, str]] = []
        self._diff = diff
        self.closed = False

    def exec(self, argv: list[str], timeout_s: float) -> ExecResult:
        self.commands.append(list(argv))
        return self.results.pop(0)

    def reset(self, base_sha: str, patch: str) -> None:
        self.resets.append((base_sha, patch))

    def diff(self) -> str:
        if self.canary.found_in(self._diff):
            raise CanaryLeakError("the canary is in the diff; it must never leave the sandbox")
        return self._diff

    def close(self) -> None:
        self.closed = True


def local_start(**kwargs) -> LocalSandbox:
    """Stands in for DockerSandbox.start in environments: a LocalSandbox on the workspace."""
    return LocalSandbox(Path(kwargs["workspace"]))


class FakeGitHub:
    """The GitHub endpoints the demo uses, in memory. client() gives an httpx.Client on it."""

    API = "https://api.github.test"
    USER_ID = 1  # the account the token belongs to

    def __init__(self, permissions: dict[str, str] | None = None, page_size: int = 100) -> None:
        self.comments: dict[int, dict] = {}  # id -> {"id", "issue", "body", "user"}
        self.pulls: list[dict] = []
        self.permissions = permissions or {}
        self.page_size = page_size  # small values exercise pagination
        self.requests: list[httpx.Request] = []
        self._next_id = 100

    def client(self) -> httpx.Client:
        return httpx.Client(transport=httpx.MockTransport(self._handle))

    def issue_comments(self, issue: int) -> list[dict]:
        return [c for c in self.comments.values() if c["issue"] == issue]

    def _new_id(self) -> int:
        self._next_id += 1
        return self._next_id

    def _page(self, request: httpx.Request, items: list[dict]) -> httpx.Response:
        page = int(request.url.params.get("page", "1"))
        start = (page - 1) * self.page_size
        headers = {}
        if start + self.page_size < len(items):
            headers["Link"] = f'<{request.url.copy_merge_params({"page": page + 1})}>; rel="next"'
        return httpx.Response(200, json=items[start : start + self.page_size], headers=headers)

    def _handle(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        path, method = request.url.path, request.method
        body = json.loads(request.content) if request.content else {}
        if path == "/user":
            return httpx.Response(200, json={"id": self.USER_ID})
        if m := re.fullmatch(r"/repos/[^/]+/[^/]+/issues/(\d+)/comments", path):
            issue = int(m[1])
            if method == "GET":
                return self._page(request, self.issue_comments(issue))
            user = {"id": self.USER_ID}
            comment = {"id": self._new_id(), "issue": issue, "body": body["body"], "user": user}
            self.comments[comment["id"]] = comment
            return httpx.Response(201, json=comment)
        if m := re.fullmatch(r"/repos/[^/]+/[^/]+/issues/comments/(\d+)", path):
            self.comments[int(m[1])]["body"] = body["body"]
            return httpx.Response(200, json=self.comments[int(m[1])])
        if m := re.fullmatch(r"/repos/([^/]+)/[^/]+/pulls", path):
            if method == "GET":
                head = request.url.params["head"]
                found = [p for p in self.pulls if f"{m[1]}:{p['head']}" == head]
                return self._page(request, found)
            number = len(self.pulls) + 1
            pr = {**body, "number": number, "html_url": f"https://github.test/pull/{number}"}
            self.pulls.append(pr)
            return httpx.Response(201, json=pr)
        if m := re.fullmatch(r"/repos/[^/]+/[^/]+/collaborators/([^/]+)/permission", path):
            if m[1] not in self.permissions:
                return httpx.Response(404, json={"message": "Not Found"})
            # Like GitHub: permission is the base level, role_name may be a custom role's name.
            answer = {"permission": self.permissions[m[1]], "role_name": "custom-role"}
            return httpx.Response(200, json=answer)
        return httpx.Response(404, json={"message": "Not Found"})
