"""Shared helpers for the pipeline tests: scripted replies, the git repo and run_tester."""

import hashlib
import json
import subprocess
from pathlib import Path

from mergewright.agent.graph import AgentDeps, recursion_limit
from mergewright.agent.pipeline import (
    build_bt_graph,
    build_btp_graph,
    build_tester_only_graph,
    initial_planner_state,
    initial_tester_state,
)
from mergewright.agent.runlog import RunLog
from mergewright.agent.tools import REPRO_TEST_FILE, Workspace
from mergewright.config import Limits
from mergewright.llm import LLMResponse, ScriptedLLM, ToolCall
from tests.fakes import LocalSandbox

REPRO_PATH = f"tests/{REPRO_TEST_FILE}"


COMMAND = "python -m pytest -q -p no:cacheprovider"


CODE = "def add(a, b):\n    return a\n"  # the bug: add ignores b


SHOWS_BUG = "from pkg import add\n\ndef test_add():\n    assert add(1, 2) == 3\n"


PASSES = "from pkg import add\n\ndef test_add():\n    assert add(1, 0) == 1\n"


def call(name: str, **args) -> LLMResponse:
    return LLMResponse(tool_calls=[ToolCall(id=f"c-{name}", name=name, arguments=json.dumps(args))])


def write(content: str) -> LLMResponse:
    return call("write_repro_test", path=REPRO_PATH, content=content)


SUBMIT = call("submit_test", summary="add(1, 2) must be 3")


def git(root: Path, *args: str) -> str:
    proc = subprocess.run(
        ["git", "-c", "user.email=t@t", "-c", "user.name=t", *args],
        cwd=root, check=True, capture_output=True, text=True,
    )  # fmt: skip
    return proc.stdout.strip()


def run_tester(
    repo: Path, replies: list[LLMResponse], limits: Limits | None = None, build=None, clock=None,
    start=initial_tester_state,
):  # fmt: skip
    """Run a Tester graph on the repo (tester-only by default). Returns the final state and
    the log events."""
    limits = limits or Limits()
    extra = {"clock": clock} if clock else {}
    log = RunLog(repo.parent / "run.jsonl", echo=None)
    sandbox = LocalSandbox(repo)
    sandbox.reset(git(repo, "rev-parse", "HEAD"), "")  # as the environment does at the start
    deps = AgentDeps(
        llm=ScriptedLLM(replies), workspace=Workspace(repo), log=log, sandbox=sandbox,
        limits=limits, test_command=COMMAND, **extra,
    )  # fmt: skip
    graph = (build or build_tester_only_graph)(deps)
    final = graph.invoke(
        start("add ignores its second argument", repo, limits),
        config={"recursion_limit": recursion_limit(limits)},
    )
    return final, log.events()


READ = call("read_file", path="pkg/__init__.py")


FIX = call("edit_file", path="pkg/__init__.py", old="return a\n", new="return a + b\n")


WRONG_FIX = call("edit_file", path="pkg/__init__.py", old="return a\n", new="return b\n")


FINISH = call("finish", summary="add now adds b")


def run_bt(repo: Path, replies: list[LLMResponse]):
    return run_tester(repo, replies, build=build_bt_graph)


DISPUTE = call("dispute_test", reason="the issue asks for 3, but the test expects 4")


RUN_REPRO = call("run_tests", test_ids=[REPRO_PATH])


def _frozen_state(repo: Path) -> dict:
    (repo / REPRO_PATH).write_text(SHOWS_BUG)
    accepted = hashlib.sha256(SHOWS_BUG.encode()).hexdigest()
    return {"repro_path": REPRO_PATH, "repro_sha256": accepted}


REPRO_ID = f"{REPRO_PATH}::test_add"


def submit_plan(**changes) -> LLMResponse:
    plan = {
        "files": ["pkg/__init__.py"], "symbols": ["add"], "root_cause": "add returns only a",
        "change": "return a + b", "acceptance": ["add(1, 2) == 3"], "scope": "local",
        "public_api_change": False, "new_module": False,
    }  # fmt: skip
    return call("submit_plan", **(plan | changes))


NO_TOOL_CALL = LLMResponse(content="The bug is in add.")


def run_btp(repo: Path, replies: list[LLMResponse], limits: Limits | None = None):
    return run_tester(repo, replies, limits, build=build_btp_graph, start=initial_planner_state)


INIT = "pkg/__init__.py"


def edit_init(old: str, new: str) -> LLMResponse:
    return call("edit_file", path=INIT, old=old, new=new)


START = [write(SHOWS_BUG), SUBMIT, submit_plan()]
