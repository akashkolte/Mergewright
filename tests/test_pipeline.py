"""The Tester graph (pipeline.py): scripted Tester replies, real pytest, no Docker, no model."""

import json
import subprocess
from pathlib import Path

import pytest

from mergewright.config import Limits
from mergewright.graph import AgentDeps, recursion_limit
from mergewright.llm import LLMResponse, ScriptedLLM, ToolCall
from mergewright.pipeline import build_tester_only_graph, initial_tester_state
from mergewright.prompts import TESTER_SYSTEM_PROMPT
from mergewright.runlog import RunLog
from mergewright.tools import REPRO_TEST_FILE, Workspace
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


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    root = tmp_path / "repo"
    (root / "pkg").mkdir(parents=True)
    (root / "pkg" / "__init__.py").write_text(CODE)
    (root / "tests").mkdir()
    (root / "tests" / "test_old.py").write_text("def test_old():\n    pass\n")
    git(root, "init", "-q")
    git(root, "add", "-A")
    git(root, "commit", "-q", "-m", "base")
    return root


def run_tester(repo: Path, replies: list[LLMResponse], limits: Limits | None = None):
    """Run the tester-only graph on the repo. Returns the final state and the log events."""
    limits = limits or Limits()
    log = RunLog(repo.parent / "run.jsonl", echo=None)
    sandbox = LocalSandbox(repo)
    sandbox.reset(git(repo, "rev-parse", "HEAD"), "")  # as the environment does at the start
    deps = AgentDeps(
        llm=ScriptedLLM(replies), workspace=Workspace(repo), log=log, sandbox=sandbox,
        limits=limits, test_command=COMMAND,
    )  # fmt: skip
    graph = build_tester_only_graph(deps)
    final = graph.invoke(
        initial_tester_state("add ignores its second argument", repo, limits),
        config={"recursion_limit": recursion_limit(limits)},
    )
    return final, log.events()


def test_the_tester_starts_with_its_rules_the_issue_and_the_repo_map(repo: Path):
    state = initial_tester_state("add ignores its second argument", repo, Limits())

    system, user = state["messages"]
    assert system["content"] == TESTER_SYSTEM_PROMPT
    assert "add ignores its second argument" in user["content"]
    assert "pkg/__init__.py: def add (1)" in user["content"]  # from the repo map


def test_a_valid_test_on_the_first_try_ends_done(repo: Path):
    final, events = run_tester(repo, [write(SHOWS_BUG), SUBMIT])

    assert (final["status"], final["repro_reasons"]) == ("DONE", ["ok"])
    assert final["repro_path"] == REPRO_PATH
    assert final["repro_test_ids"] == [f"{REPRO_PATH}::test_add"]
    tools = [(e["agent"], e["tool"]) for e in events if e["event"] == "tool_call"]
    assert tools == [("tester", "write_repro_test"), ("tester", "submit_test")]


def test_a_bad_test_gets_one_retry_with_the_reason(repo: Path):
    final, events = run_tester(repo, [write(PASSES), SUBMIT, write(SHOWS_BUG), SUBMIT])

    assert (final["status"], final["repro_reasons"]) == ("DONE", ["passes_on_base", "ok"])
    retry = next(
        m for m in final["messages"] if "does not show the bug yet" in (m["content"] or "")
    )
    assert "a test passes on the current code" in retry["content"]
    checks = [e for e in events if e["event"] == "repro_check"]
    assert [(e["attempt"], e["valid"]) for e in checks] == [(1, False), (2, True)]


def test_two_bad_tries_end_not_reproduced(repo: Path):
    final, _ = run_tester(repo, [write(PASSES), SUBMIT, write(PASSES), SUBMIT])

    assert final["status"] == "NOT_REPRODUCED"
    assert final["repro_reasons"] == ["passes_on_base", "passes_on_base"]
    assert final["repro_test_ids"] == []


def test_submitting_without_a_test_file_counts_as_a_try(repo: Path):
    final, _ = run_tester(repo, [SUBMIT, SUBMIT])

    assert final["status"] == "NOT_REPRODUCED"
    assert final["repro_reasons"] == ["no_file", "no_file"]


def test_only_the_test_file_is_checked_not_other_files_left_in_the_workspace(repo: Path):
    (repo / "leftover.txt").write_text("written by a test run\n")

    final, _ = run_tester(repo, [write(SHOWS_BUG), SUBMIT])

    assert final["status"] == "DONE"
    assert not (repo / "leftover.txt").exists()  # the check reset the workspace to base + test


def test_the_tester_has_its_own_step_cap(repo: Path):
    reads = [call("read_file", path="pkg/__init__.py")] * 5

    final, _ = run_tester(repo, reads, Limits(tester_max_steps=3))

    assert (final["status"], final["reason"]) == ("FAILED_BUDGET", "step cap 3")
