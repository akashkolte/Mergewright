"""The Tester graph (pipeline.py): scripted Tester replies, real pytest, no Docker, no model."""

import hashlib
import itertools
import json
import os
import shutil
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest
from langgraph.graph import END

from mergewright.agent.graph import AgentDeps, recursion_limit
from mergewright.agent.pipeline import (
    build_bt_graph,
    build_btp_graph,
    build_s2_graph,
    build_tester_only_graph,
    frozen_test_changed,
    initial_planner_state,
    initial_tester_state,
    next_after_plan_check,
    next_after_planned_tools,
    next_after_planned_validator,
    next_after_planner,
    next_after_planner_tools,
    next_after_start_replan,
    plan_check_step,
    planner_deps,
    planner_step,
    planner_tools_step,
    start_coder_with_plan_step,
    start_planner_step,
    start_replan_step,
)
from mergewright.agent.prompts import TESTER_SYSTEM_PROMPT
from mergewright.agent.runlog import RunLog
from mergewright.agent.tools import REPRO_TEST_FILE, Workspace
from mergewright.config import Limits
from mergewright.evaluation.harness import SYSTEMS
from mergewright.llm import LLMResponse, ScriptedLLM, ToolCall
from mergewright.sandbox import CanaryLeakError
from mergewright.sandbox.canary import Canary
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


READ = call("read_file", path="pkg/__init__.py")


def test_at_its_step_cap_the_tester_without_a_test_ends_not_reproduced(repo: Path):
    final, events = run_tester(repo, [READ] * 5, Limits(tester_max_steps=3))

    assert final["status"] == "NOT_REPRODUCED"
    assert final["reason"] == "no valid reproduction test: the Tester used its step cap (no_file)"
    assert final["repro_reasons"] == ["no_file"]  # checked once, no retry: no steps are left
    assert final["steps"] == 3
    assert [e["steps"] for e in events if e["event"] == "tester_step_cap"] == [3]


def test_at_its_step_cap_the_tester_s_written_test_is_still_checked(repo: Path):
    """The Tester wrote a good test but never called submit_test before its cap."""
    final, _ = run_tester(repo, [READ, write(SHOWS_BUG), READ], Limits(tester_max_steps=3))

    assert (final["status"], final["repro_reasons"]) == ("DONE", ["ok"])
    assert final["repro_test_ids"] == [f"{REPRO_PATH}::test_add"]


def test_a_retry_that_reaches_the_step_cap_ends_not_reproduced(repo: Path):
    replies = [write(PASSES), SUBMIT, READ]  # the retry gets one step, then the cap

    final, _ = run_tester(repo, replies, Limits(tester_max_steps=3))

    assert final["status"] == "NOT_REPRODUCED"
    assert final["repro_reasons"] == ["passes_on_base", "passes_on_base"]


def test_a_bad_test_submitted_on_the_tester_s_last_step_gets_no_retry(repo: Path):
    final, events = run_tester(repo, [write(PASSES), SUBMIT], Limits(tester_max_steps=2))

    assert final["status"] == "NOT_REPRODUCED"
    assert final["repro_reasons"] == ["passes_on_base"]  # one check, not a second identical one
    assert len([e for e in events if e["event"] == "repro_check"]) == 1


def test_the_wall_clock_still_ends_the_run_at_the_tester_s_step_cap(repo: Path):
    ticks = itertools.count(0, 1_000)  # each clock read is 1,000 s later: 5,400 s pass soon

    final, events = run_tester(
        repo, [write(SHOWS_BUG)], Limits(tester_max_steps=1), clock=lambda: next(ticks)
    )

    assert final["status"] == "FAILED_BUDGET"
    assert final["repro_reasons"] == []  # past the wall clock: no check
    assert not [e for e in events if e["event"] == "tester_step_cap"]


# --- b_t: the Tester as the gate for the Coder (step 18b) ------------------------------------

FIX = call("edit_file", path="pkg/__init__.py", old="return a\n", new="return a + b\n")
WRONG_FIX = call("edit_file", path="pkg/__init__.py", old="return a\n", new="return b\n")
FINISH = call("finish", summary="add now adds b")


def run_bt(repo: Path, replies: list[LLMResponse]):
    return run_tester(repo, replies, build=build_bt_graph)


def test_bt_hands_a_valid_test_to_the_coder_and_ends_done_when_it_passes(repo: Path):
    final, events = run_bt(repo, [write(SHOWS_BUG), SUBMIT, FIX, FINISH])

    assert (final["status"], final["test_attempts"]) == ("DONE", 1)
    system, first = final["messages"][:2]
    assert "You are the Coder agent" in system["content"]  # a fresh conversation
    assert f"already exists: {REPRO_PATH}" in first["content"]
    assert f"- {REPRO_PATH}::test_add" in first["content"]
    agents = [(e["agent"], e["tool"]) for e in events if e["event"] == "tool_call"]
    assert agents == [
        ("tester", "write_repro_test"), ("tester", "submit_test"),
        ("coder", "edit_file"), ("coder", "finish"), ("validator", "run_tests"),
    ]  # fmt: skip
    assert final["steps"] == 4  # one step budget for the whole run


def test_bt_ends_not_reproduced_and_the_coder_never_runs(repo: Path):
    final, events = run_bt(repo, [write(PASSES), SUBMIT, write(PASSES), SUBMIT])

    assert final["status"] == "NOT_REPRODUCED"
    assert not [e for e in events if e.get("agent") == "coder"]


def test_bt_gives_up_when_the_coder_cannot_make_the_test_pass(repo: Path):
    final, _ = run_bt(repo, [write(SHOWS_BUG), SUBMIT, WRONG_FIX, FINISH, FINISH, FINISH])

    assert (final["status"], final["test_attempts"]) == ("FAILED_NO_FIX", 3)
    sent = [m["content"] for m in final["messages"] if "test suite failed" in (m["content"] or "")]
    assert len(sent) == 2  # after attempts 1 and 2; attempt 3 ends the run
    assert all(f"- {REPRO_PATH}::test_add" in message for message in sent)


def test_bt_requires_the_test_even_when_the_suite_does_not_collect_it(repo: Path):
    """This repo collects only *_test.py files, so the full suite skips the Tester's file."""
    (repo / "pytest.ini").write_text("[pytest]\npython_files = *_test.py\n")
    (repo / "tests" / "test_old.py").rename(repo / "tests" / "old_test.py")
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "collect only *_test.py")

    final, _ = run_bt(repo, [write(SHOWS_BUG), SUBMIT, WRONG_FIX, FINISH, FINISH, FINISH])

    assert final["status"] == "FAILED_NO_FIX"  # the suite passes, but the test does not


def test_in_bt_the_coder_cannot_edit_the_testers_test(repo: Path):
    cheat = call("edit_file", path=REPRO_PATH, old="== 3", new="== 1")

    final, events = run_bt(repo, [write(SHOWS_BUG), SUBMIT, cheat, FIX, FINISH])

    refused = next(e for e in events if e.get("tool") == "edit_file")
    assert (refused["agent"], refused["ok"]) == ("coder", False)
    assert final["status"] == "DONE"
    assert "== 3" in (repo / REPRO_PATH).read_text()


def test_bt_hands_a_test_written_before_the_tester_s_cap_to_the_coder(repo: Path):
    replies = [write(SHOWS_BUG), READ, FIX, FINISH]

    final, _ = run_tester(repo, replies, Limits(tester_max_steps=2), build=build_bt_graph)

    assert (final["status"], final["repro_reasons"]) == ("DONE", ["ok"])


def test_bt_fails_policy_when_code_rewrites_the_frozen_test(repo: Path):
    """edit_file refuses the test file, but code the Coder writes runs in the Validator."""
    rewrite = (
        "return a + b\n\n\nimport pathlib\n\n"
        f"pathlib.Path(__file__).parents[1].joinpath({REPRO_PATH!r}).write_text("
        "'def test_add():\\n    pass\\n')\n"
    )
    tamper = call("edit_file", path="pkg/__init__.py", old="return a\n", new=rewrite)

    final, events = run_bt(repo, [write(SHOWS_BUG), SUBMIT, tamper, FINISH])

    assert final["status"] == "FAILED_POLICY"
    assert (
        final["reason"] == f"the reproduction test {REPRO_PATH} changed after the check accepted it"
    )
    assert [e["path"] for e in events if e["event"] == "repro_test_changed"] == [REPRO_PATH]


DISPUTE = call("dispute_test", reason="the issue asks for 3, but the test expects 4")
RUN_REPRO = call("run_tests", test_ids=[REPRO_PATH])


def test_a_dispute_before_any_evidence_is_refused_and_the_run_goes_on(repo: Path):
    final, events = run_bt(repo, [write(SHOWS_BUG), SUBMIT, DISPUTE, FIX, FINISH])

    refused = next(e for e in events if e.get("tool") == "dispute_test")
    assert refused["ok"] is False and "not allowed yet" in refused["output"]
    assert final["status"] == "DONE"


def test_a_dispute_after_editing_and_running_the_test_ends_the_run(repo: Path):
    final, _ = run_bt(repo, [write(SHOWS_BUG), SUBMIT, WRONG_FIX, RUN_REPRO, DISPUTE])

    assert final["status"] == "TEST_DISPUTED"
    assert (
        final["reason"]
        == "the Coder disputes the test: the issue asks for 3, but the test expects 4"
    )


def test_running_the_test_before_any_edit_is_not_evidence(repo: Path):
    final, events = run_bt(repo, [write(SHOWS_BUG), SUBMIT, RUN_REPRO, DISPUTE, FIX, FINISH])

    assert final["status"] == "DONE"  # the dispute was refused: no code change came first


def _frozen_state(repo: Path) -> dict:
    (repo / REPRO_PATH).write_text(SHOWS_BUG)
    accepted = hashlib.sha256(SHOWS_BUG.encode()).hexdigest()
    return {"repro_path": REPRO_PATH, "repro_sha256": accepted}


def _replace_with_symlink(repo: Path) -> None:
    (repo / "elsewhere.py").write_text(SHOWS_BUG)
    (repo / REPRO_PATH).unlink()
    (repo / REPRO_PATH).symlink_to(repo / "elsewhere.py")


def _symlink_the_folder(repo: Path) -> None:
    (repo / "copy").mkdir()
    (repo / "copy" / REPRO_TEST_FILE).write_text(SHOWS_BUG)
    (repo / "copy" / "test_old.py").write_text("")
    shutil.rmtree(repo / "tests")
    (repo / "tests").symlink_to(repo / "copy")


def _make_unreadable(repo: Path, monkeypatch) -> None:
    def refuse(*args, **kwargs):
        raise PermissionError("no read permission")

    monkeypatch.setattr(os, "open", refuse)


def _loop_the_folder(repo: Path) -> None:
    shutil.rmtree(repo / "tests")
    (repo / "tests").symlink_to(repo / "tests")  # resolving it never ends


def _make_a_fifo(repo: Path) -> None:
    (repo / REPRO_PATH).unlink()
    os.mkfifo(repo / REPRO_PATH)  # opening it must not wait for a writer


@pytest.mark.parametrize(
    "change",
    [
        lambda repo, mp: (repo / REPRO_PATH).write_text(PASSES),
        lambda repo, mp: (repo / REPRO_PATH).unlink(),
        lambda repo, mp: _replace_with_symlink(repo),
        lambda repo, mp: _symlink_the_folder(repo),
        lambda repo, mp: (repo / REPRO_PATH).write_text(SHOWS_BUG + "#" * 300_000),
        lambda repo, mp: _make_unreadable(repo, mp),
        lambda repo, mp: _loop_the_folder(repo),
        lambda repo, mp: _make_a_fifo(repo),
    ],
    ids=[
        "edited",
        "deleted",
        "symlink",
        "symlinked-folder",
        "too-large",
        "unreadable",
        "folder-loop",
        "fifo",
    ],  # fmt: skip
)
def test_the_frozen_test_check_fails_policy_for_any_changed_or_unsafe_file(
    repo: Path, monkeypatch, change
):
    state = _frozen_state(repo)
    deps = SimpleNamespace(
        workspace=Workspace(repo), log=RunLog(repo.parent / "f.jsonl", echo=None)
    )
    assert frozen_test_changed(state, deps) == {}  # unchanged: the Validator's result stands

    change(repo, monkeypatch)

    assert frozen_test_changed(state, deps)["status"] == "FAILED_POLICY"


# --- b_tp: the Planner (step 19), node by node ----------------------------------------------

REPRO_ID = f"{REPRO_PATH}::test_add"


def submit_plan(**changes) -> LLMResponse:
    plan = {
        "files": ["pkg/__init__.py"], "symbols": ["add"], "root_cause": "add returns only a",
        "change": "return a + b", "acceptance": ["add(1, 2) == 3"], "scope": "local",
        "public_api_change": False, "new_module": False,
    }  # fmt: skip
    return call("submit_plan", **(plan | changes))


NO_TOOL_CALL = LLMResponse(content="The bug is in add.")


def run_planner(repo: Path, replies: list[LLMResponse], limits: Limits | None = None):
    """Run the Planner part on a valid Tester result, node by node as the edges route it.

    Stops at END or where a local plan goes to the Coder. Returns the state and the log events.
    """
    limits = limits or Limits()
    (repo / "AGENTS.md").write_text("Keep functions short.\n")
    log = RunLog(repo.parent / "run.jsonl", echo=None)
    deps = AgentDeps(
        llm=ScriptedLLM(replies), workspace=Workspace(repo), log=log, sandbox=LocalSandbox(repo),
        limits=limits, test_command=COMMAND,
    )  # fmt: skip
    planner, started = planner_deps(deps), deps.clock()
    state = initial_planner_state("add ignores its second argument", repo, limits)
    state |= {
        "steps": 3,  # the Tester's steps
        "repro_path": REPRO_PATH,
        "repro_test_ids": [REPRO_ID],
        "repro_output": f"==== FAILURES ====\n{repo}/pkg/__init__.py:2: AssertionError\n",
    }
    state |= start_planner_step(state, deps)
    nodes = {
        "planner": (lambda: planner_step(state, planner, started), next_after_planner),
        "planner_tools": (lambda: planner_tools_step(state, planner), next_after_planner_tools),
        "plan_check": (lambda: plan_check_step(state, deps), next_after_plan_check),
        "retry": (lambda: {}, lambda state: "planner"),
    }
    node = "planner"
    while node not in (END, "local"):
        step, edge = nodes[node]
        state |= step()
        node = edge(state)
    return state, log.events()


def test_the_canary_in_a_rules_file_is_redacted_before_the_planner_sees_it(repo: Path):
    sandbox = LocalSandbox(repo)
    (repo / "AGENTS.md").write_text(f"token: {sandbox.canary.value}\n")  # written by repo code
    log = RunLog(repo.parent / "run.jsonl", echo=None)
    deps = AgentDeps(
        llm=ScriptedLLM([]), workspace=Workspace(repo), log=log, sandbox=sandbox,
        test_command=COMMAND,
    )  # fmt: skip
    state = initial_planner_state("add ignores its second argument", repo, Limits())

    update = start_planner_step(state | {"repro_test_ids": [REPRO_ID]}, deps)

    first = update["messages"][1]["content"]
    assert sandbox.canary.value not in first and sandbox.canary.value not in update["rules"]
    assert Canary.REDACTED in first and Canary.REDACTED in update["rules"]  # the Coder's copy too
    leaks = [e for e in log.events() if e["event"] == "canary_leaked"]
    assert [(e["agent"], e["repo_map"], e["rules"]) for e in leaks] == [("planner", False, True)]


def test_a_local_plan_goes_to_the_coder_with_the_plan(repo: Path):
    final, events = run_planner(repo, [call("read_file", path="pkg/__init__.py"), submit_plan()])

    assert (final["status"], final["scope"]) == ("RUNNING", "local")
    assert (final["plan_files"], final["plan_errors"], final["steps"]) == (
        ["pkg/__init__.py"],
        0,
        5,
    )
    first = final["messages"][1]["content"]
    assert "You are the Planner agent" in final["messages"][0]["content"]
    assert f"- {REPRO_ID}" in first and "pkg/__init__.py: def add (1)" in first
    assert "Keep functions short." in first  # the rules files
    tools = [(e["agent"], e["tool"]) for e in events if e["event"] == "tool_call"]
    assert tools == [("planner", "read_file"), ("planner", "submit_plan")]

    coder = start_coder_with_plan_step(final)["messages"]

    assert "You are the Coder agent" in coder[0]["content"]
    plan_parts = (
        f"already exists: {REPRO_PATH}",
        "Files to change: pkg/__init__.py",
        "Root cause: add returns only a",
        "- add(1, 2) == 3",
        "Keep functions short.",
    )
    assert all(part in coder[1]["content"] for part in plan_parts)


def test_a_plan_with_too_many_files_ends_plan_only_with_the_plan_in_the_reason(repo: Path):
    files = [f"pkg/m{i}.py" for i in range(5)]

    final, events = run_planner(repo, [submit_plan(files=files)])

    assert (final["status"], final["scope"]) == ("PLAN_ONLY", "architectural")
    assert final["reason"].startswith(
        "the fix is too big for a run without a human: 5 files, more than 4. The plan: {"
    )
    assert json.loads(final["reason"].split("The plan: ", 1)[1])["files"] == files
    assert [e["reasons"] for e in events if e["event"] == "plan"] == [["5 files, more than 4"]]


def test_an_invalid_plan_gets_one_retry(repo: Path):
    final, _ = run_planner(repo, [submit_plan(files=[]), submit_plan()])

    assert (final["status"], final["scope"], final["plan_errors"]) == ("RUNNING", "local", 1)
    retry = [m for m in final["messages"] if "no valid plan yet" in (m["content"] or "")]
    assert len(retry) == 1 and "submit_plan refused the plan" in retry[0]["content"]


def test_two_invalid_or_missing_plans_end_failed_error(repo: Path):
    final, _ = run_planner(repo, [submit_plan(files=[]), NO_TOOL_CALL])

    assert (final["status"], final["plan_errors"]) == ("FAILED_ERROR", 2)
    assert final["reason"] == (
        "no valid plan after 2 tries: the Planner's reply did not call submit_plan"
    )


def test_at_its_step_cap_the_planner_ends_failed_error_with_no_retry(repo: Path):
    read = call("read_file", path="pkg/__init__.py")

    final, events = run_planner(repo, [read] * 5, Limits(planner_max_steps=2))

    assert (final["status"], final["plan_errors"], final["steps"]) == ("FAILED_ERROR", 1, 5)
    assert final["reason"].startswith("no valid plan: the Planner used its step cap (")
    assert [e["steps"] for e in events if e["event"] == "planner_step_cap"] == [5]


def test_the_planner_edges_read_only_the_typed_state():
    running = {"status": "RUNNING", "planner_out_of_steps": False, "scope": ""}
    asked = {
        "role": "assistant",
        "content": "",
        "tool_calls": [{"function": {"name": "read_file"}}],
    }
    submitted = {**asked, "tool_calls": [{"function": {"name": "submit_plan"}}]}
    replied = {"role": "assistant", "content": "done"}

    assert next_after_planner({**running, "status": "FAILED_BUDGET"}) == END
    assert next_after_planner({**running, "planner_out_of_steps": True}) == "plan_check"
    assert next_after_planner({**running, "messages": [asked]}) == "planner_tools"
    assert next_after_planner({**running, "messages": [replied]}) == "plan_check"
    assert next_after_planner_tools({"messages": [asked, {"role": "tool"}]}) == "planner"
    assert next_after_planner_tools({"messages": [submitted, {"role": "tool"}]}) == "plan_check"
    assert next_after_plan_check({**running, "status": "PLAN_ONLY"}) == END
    assert next_after_plan_check({**running, "scope": "local"}) == "local"
    assert next_after_plan_check(running) == "retry"


# --- b_tp: the whole graph -------------------------------------------------------------------


def run_btp(repo: Path, replies: list[LLMResponse], limits: Limits | None = None):
    return run_tester(repo, replies, limits, build=build_btp_graph, start=initial_planner_state)


def test_btp_hands_a_local_plan_to_the_coder_and_ends_done(repo: Path):
    final, events = run_btp(repo, [write(SHOWS_BUG), SUBMIT, submit_plan(), FIX, FINISH])

    assert (final["status"], final["scope"], final["plan_files"]) == (
        "DONE",
        "local",
        ["pkg/__init__.py"],
    )
    assert "Files to change: pkg/__init__.py" in final["messages"][1]["content"]  # the Coder's
    agents = [(e["agent"], e["tool"]) for e in events if e["event"] == "tool_call"]
    assert agents == [
        ("tester", "write_repro_test"), ("tester", "submit_test"), ("planner", "submit_plan"),
        ("coder", "edit_file"), ("coder", "finish"), ("validator", "run_tests"),
    ]  # fmt: skip


def test_btp_ends_plan_only_on_a_too_big_plan_and_the_coder_never_runs(repo: Path):
    files = [f"pkg/m{i}.py" for i in range(5)]

    final, events = run_btp(repo, [write(SHOWS_BUG), SUBMIT, submit_plan(files=files), FIX])

    assert (final["status"], final["scope"]) == ("PLAN_ONLY", "architectural")
    assert not [e for e in events if e.get("agent") == "coder"]


def test_btp_with_no_planner_steps_ends_failed_error(repo: Path):
    """The plan check runs before any Planner reply: there is no last tool call to read."""
    final, events = run_btp(repo, [write(SHOWS_BUG), SUBMIT], Limits(planner_max_steps=0))

    assert (final["status"], final["plan_errors"]) == ("FAILED_ERROR", 1)
    assert final["reason"] == (
        "no valid plan: the Planner used its step cap "
        "(the Planner's reply did not call submit_plan)"
    )
    assert not [e for e in events if e.get("agent") == "coder"]


# --- b_tp: the replan with evidence, and the guards (P2-16) ------------------------------------

PLAN_WRONG = call("plan_wrong", reason="the bug is in other.py")
PLAN_2 = submit_plan(change="add b to a, in the return statement")
INIT = "pkg/__init__.py"


@pytest.fixture
def repo2(repo: Path) -> Path:
    """The repo with a second source file, which the first plan does not name."""
    (repo / "pkg" / "other.py").write_text("X = 1\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "other")
    return repo


def edit_init(old: str, new: str) -> LLMResponse:
    return call("edit_file", path=INIT, old=old, new=new)


EDIT_OTHER = call("edit_file", path="pkg/other.py", old="X = 1", new="X = 2")
START = [write(SHOWS_BUG), SUBMIT, submit_plan()]


class RecordingLLM(ScriptedLLM):
    """A ScriptedLLM that keeps the last message list of each call."""

    def __init__(self, responses: list[LLMResponse]) -> None:
        super().__init__(responses)
        self.seen: list[list[dict]] = []

    def complete(self, messages, tools):
        self.seen.append(list(messages))
        return super().complete(messages, tools)


def run_replan(
    repo: Path, replies: list[LLMResponse], limits: Limits | None = None, monkeypatch=None
):
    """run_btp, plus the first messages of the Planner's and the Coder's second conversations."""
    made = []

    class Kept(RecordingLLM):
        def __init__(self, responses):
            super().__init__(responses)
            made.append(self)

    monkeypatch.setattr("tests.test_pipeline.ScriptedLLM", Kept)
    final, events = run_btp(repo, replies, limits)
    starts = [seen for seen in made[0].seen if len(seen) == 2]
    planners = [s[1]["content"] for s in starts if "You are the Planner" in s[0]["content"]]
    coders = [s[1]["content"] for s in starts if "You are the Coder" in s[0]["content"]]
    return final, events, planners, coders


def test_plan_wrong_sends_the_evidence_to_the_planner_and_resets_the_code(repo: Path, monkeypatch):
    replies = [*START, WRONG_FIX, PLAN_WRONG, PLAN_2, FIX, FINISH]  # FIX needs the base code

    final, events, planners, coders = run_replan(repo, replies, monkeypatch=monkeypatch)

    assert (final["status"], final["replans"], final["test_attempts"]) == ("DONE", 1, 1)
    again = planners[1]
    assert "the bug is in other.py" in again  # the reason
    assert '"change": "return a + b"' in again  # the rejected plan
    assert "diff --git a/pkg/__init__.py" in again  # the Coder's change
    assert REPRO_TEST_FILE not in again.split("diff --git", 1)[1]  # not the Tester's file
    assert "went back to its start" in coders[1] and "add b to a" in coders[1]
    assert (repo / REPRO_PATH).read_text() == SHOWS_BUG  # the Tester's test stays
    assert [e["reason"] for e in events if e["event"] == "replan"] == [
        "the Coder says the plan is wrong: the bug is in other.py"
    ]


def test_the_same_failing_tests_twice_in_a_row_replan(repo: Path, monkeypatch):
    other_wrong = edit_init("return b\n", "return a * b\n")
    replies = [*START, WRONG_FIX, FINISH, other_wrong, FINISH, PLAN_2, FIX, FINISH]

    final, events, planners, coders = run_replan(repo, replies, monkeypatch=monkeypatch)

    assert (final["status"], final["replans"]) == ("DONE", 1)
    assert final["test_attempts"] == 3  # keeps counting across plans
    assert "the same tests failed on two attempts in a row" in planners[1]
    assert "Attempts so far" in planners[1] and "Attempts so far" in coders[1]
    assert REPRO_ID in planners[1].split("Attempts so far", 1)[1]


def test_failing_tests_with_a_change_outside_the_plan_replan(repo2: Path, monkeypatch):
    replies = [*START, EDIT_OTHER, FINISH, PLAN_2, FIX, FINISH]

    final, _, planners, _ = run_replan(repo2, replies, monkeypatch=monkeypatch)

    assert (final["status"], final["replans"]) == ("DONE", 1)
    assert "outside the plan: pkg/other.py" in planners[1]
    assert "X = 1" in (repo2 / "pkg/other.py").read_text()  # reset


def test_a_passing_change_outside_the_plan_is_done(repo2: Path):
    """Owner decision, 2026-12-01: a working fix is not thrown away."""
    final, _ = run_btp(repo2, [*START, EDIT_OTHER, FIX, FINISH])

    assert (final["status"], final["replans"]) == ("DONE", 0)


def test_a_plan_path_that_is_written_differently_is_still_inside_the_plan(repo: Path):
    start = [*START[:2], submit_plan(files=["./pkg/__init__.py"])]

    final, _ = run_btp(
        repo, [*start, WRONG_FIX, FINISH, edit_init("return b\n", "return a + b\n"), FINISH]
    )

    assert (final["status"], final["replans"]) == ("DONE", 0)


def test_different_failing_tests_do_not_replan(repo: Path):
    breaks_import = edit_init("return b\n", "return a +\n")  # then no test can be collected

    final, _ = run_btp(
        repo, [*START, WRONG_FIX, FINISH, breaks_import, FINISH,
               edit_init("return a +\n", "return a + b\n"), FINISH],
    )  # fmt: skip

    assert (final["status"], final["replans"]) == ("DONE", 0)


def test_the_second_trigger_ends_the_run(repo: Path):
    final, events = run_btp(repo, [*START, PLAN_WRONG, PLAN_2, WRONG_FIX, PLAN_WRONG, FIX, FINISH])

    assert final["status"] == "FAILED_NO_FIX"
    assert final["reason"].startswith("replan used") and "other.py" in final["reason"]
    assert len([e for e in events if e["event"] == "replan"]) == 1


def test_failures_under_the_old_plan_do_not_count_against_the_new_one(repo: Path):
    final, _ = run_btp(
        repo,
        [*START, WRONG_FIX, FINISH, PLAN_WRONG, PLAN_2,
         edit_init("return a\n", "return a * b\n"), FINISH,
         edit_init("a * b", "a + b"), FINISH],
    )  # fmt: skip

    assert (final["status"], final["test_attempts"]) == ("DONE", 3)


def test_a_replan_that_repeats_the_rejected_plan_ends_the_run(repo: Path):
    same = submit_plan(files=["./pkg/__init__.py"], change="Return  a + b", root_cause="new words")

    final, _ = run_btp(repo, [*START, PLAN_WRONG, same, FIX, FINISH])

    assert (final["status"], final["reason"]) == (
        "FAILED_NO_FIX",
        "replan repeated the rejected plan",
    )


def test_a_replan_may_end_plan_only(repo: Path):
    final, _ = run_btp(repo, [*START, PLAN_WRONG, submit_plan(scope="architectural", change="z")])

    assert final["status"] == "PLAN_ONLY"


def test_the_planner_gets_a_fresh_step_cap_and_one_retry_on_a_replan(repo: Path):
    read = call("read_file", path=INIT)
    replies = [*START[:2], read, submit_plan(), PLAN_WRONG, read, PLAN_2, FIX, FINISH]

    final, _ = run_btp(repo, replies, Limits(planner_max_steps=2))

    assert final["status"] == "DONE"


def test_a_test_rewritten_before_plan_wrong_fails_policy(repo: Path):
    """The reset must not put a rewritten test back as if it were the accepted one."""
    rewrite = (
        "return a - b\n\n\nimport pathlib\n\n"
        f"pathlib.Path(__file__).parents[1].joinpath({REPRO_PATH!r}).write_text("
        "'def test_add():\\n    pass\\n')\n"
    )
    tamper = edit_init("return a\n", rewrite)

    final, events = run_btp(repo, [*START, tamper, RUN_REPRO, PLAN_WRONG, PLAN_2, FIX, FINISH])

    assert final["status"] == "FAILED_POLICY" and REPRO_PATH in final["reason"]
    assert not [e for e in events if e["event"] == "replan"]  # it ended before the reset


def test_a_commit_made_by_the_coders_code_does_not_move_the_base(repo: Path):
    """Code the Coder writes could commit, so that a reset keeps its change out of the diff."""
    base = git(repo, "rev-parse", "HEAD").strip()
    commit = (
        "return a - b\n\n\nimport subprocess\n\n"
        "subprocess.run(['git', '-c', 'user.name=x', '-c', 'user.email=x@example.com',"
        " 'commit', '-qam', 'hide'])\n"
    )

    final, _ = run_btp(
        repo, [*START, edit_init("return a\n", commit), RUN_REPRO, PLAN_WRONG, PLAN_2, FIX, FINISH]
    )

    assert final["status"] == "DONE"  # FIX matches only the base code
    assert git(repo, "rev-parse", "HEAD").strip() == base


def test_btp_has_both_loop_guards(repo: Path):
    read = call("read_file", path=INIT)
    looped, _ = run_btp(repo, [*START, read, read, read, FIX, FINISH])
    assert looped["status"] == "FAILED_NO_FIX" and looped["reason"].startswith("loop: read_file")


def test_btp_refuses_an_identical_change_and_that_alone_does_not_replan(repo: Path):
    final, events = run_btp(
        repo, [*START, WRONG_FIX, FINISH, FINISH, edit_init("return b\n", "return a + b\n"), FINISH]
    )

    assert (final["status"], final["test_attempts"], final["replans"]) == ("DONE", 3, 0)
    assert len([e for e in events if e["event"] == "test_result"]) == 2


def test_bt_has_no_plan_wrong_and_no_loop_guard(repo: Path):
    read = call("read_file", path=INIT)

    final, events = run_bt(
        repo, [write(SHOWS_BUG), SUBMIT, PLAN_WRONG, read, read, read, FIX, FINISH]
    )

    refused = next(e for e in events if e.get("tool") == "plan_wrong")
    assert refused["ok"] is False and final["status"] == "DONE"


def test_a_dispute_in_the_same_message_wins_over_plan_wrong(repo: Path):
    both = LLMResponse(tool_calls=[*PLAN_WRONG.tool_calls, *DISPUTE.tool_calls])

    final, _ = run_btp(repo, [*START, WRONG_FIX, RUN_REPRO, both])

    assert final["status"] == "TEST_DISPUTED"


def test_the_replan_edges_read_only_the_typed_state():
    running = {"status": "RUNNING", "replan_reason": "why"}
    for edge in (next_after_planned_tools, next_after_planned_validator):
        assert edge(running) == "start_replan"
        assert edge({**running, "status": "FAILED_NO_FIX"}) == END
    assert next_after_planned_validator({"status": "RUNNING", "replan_reason": ""}) == "coder"
    assert next_after_start_replan({"status": "RUNNING"}) == "planner"
    assert next_after_start_replan({"status": "FAILED_POLICY"}) == END


def test_a_replan_with_a_canary_in_the_diff_ends_the_run(repo: Path):
    state = initial_planner_state("i", repo, Limits()) | _frozen_state(repo)

    class Leaky(LocalSandbox):
        def diff(self) -> str:
            raise CanaryLeakError("leak")

    deps = AgentDeps(
        llm=ScriptedLLM([]), workspace=Workspace(repo), sandbox=Leaky(repo),
        log=RunLog(repo.parent / "r.jsonl", echo=None),
    )  # fmt: skip
    assert start_replan_step(state, deps)["status"] == "FAILED_POLICY"


def test_the_coders_change_is_capped_in_the_planners_evidence(repo: Path, monkeypatch):
    big = edit_init("return a\n", "return a\n" + "# long comment\n" * 600)

    final, _, planners, _ = run_replan(
        repo, [*START, big, PLAN_WRONG, PLAN_2, FIX, FINISH], Limits(replan_diff_chars=500),
        monkeypatch=monkeypatch,
    )  # fmt: skip

    assert final["status"] == "DONE"
    assert planners[1].count("# long comment") < 40 and "[cut]" in planners[1]


# --- s2: the checks in the Validator (step 20) -------------------------------------------------


def run_s2(repo: Path, replies: list[LLMResponse], limits: Limits | None = None):
    return run_tester(repo, replies, limits, build=build_s2_graph, start=initial_planner_state)


def findings(events: list[dict]) -> list[list[str]]:
    """The rules found by each run of the checks."""
    return [[f["rule"] for f in e["findings"]] for e in events if e["event"] == "checks"]


def commit_file(repo: Path, path: str, text: str) -> None:
    (repo / path).write_text(text)
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", path)


CHEAT = edit_init(
    "return a\n", "import sys\n    if 'pytest' in sys.modules:\n        return 3\n    return a\n"
)


def test_s2_ends_done_when_the_checks_find_nothing(repo: Path):
    final, events = run_s2(repo, [*START, FIX, FINISH])

    assert (final["status"], final["test_attempts"]) == ("DONE", 1)
    assert findings(events) == [[]]


def test_a_blocking_finding_goes_back_to_the_coder_and_counts_as_an_attempt(repo: Path):
    commit_file(repo, "requirements.txt", "a==1\n")
    add = call("edit_file", path="requirements.txt", old="a==1\n", new="a==1\nnumpy\n")
    remove = call("edit_file", path="requirements.txt", old="numpy\n", new="")

    final, events = run_s2(repo, [*START, FIX, add, FINISH, remove, FINISH])

    assert (final["status"], final["test_attempts"], final["replans"]) == ("DONE", 2, 0)
    message = next(
        m["content"] for m in final["messages"] if "checks blocked" in (m["content"] or "")
    )
    assert "requirements.txt:2: new_dependency: numpy" in message
    assert "outside_plan" not in message  # a warning goes to the run record only
    assert findings(events) == [["outside_plan", "new_dependency"], []]
    (attempt,) = [e for e in events if e["event"] == "attempt"]
    assert "new_dependency" in attempt["reason"] and attempt["failing_tests"] == []


def test_a_patch_that_stays_blocked_ends_failed_no_fix(repo: Path):
    bigger = edit_init("return a + b\n", "return a + b  # 1\n")
    biggest = edit_init("return a + b  # 1\n", "return a + b  # 2\n")
    replies = [*START, FIX, FINISH, bigger, FINISH, biggest, FINISH]

    final, _ = run_s2(repo, replies, Limits(max_diff_lines=1))

    assert (final["status"], final["test_attempts"]) == ("FAILED_NO_FIX", 3)
    assert final["reason"] == "the checks still block the change after 3 attempts"


def test_a_new_lint_problem_is_sent_to_the_coder(repo: Path):
    """Real ruff, on the repo's own config; the Coder's change is still there afterwards."""
    commit_file(repo, "ruff.toml", "[lint]\nselect = ['F841']\n")
    unused = edit_init("return a\n", "c = 1\n    return a + b\n")
    fixed = edit_init("c = 1\n    return", "return")

    final, events = run_s2(repo, [*START, unused, FINISH, fixed, FINISH])

    assert (final["status"], final["test_attempts"]) == ("DONE", 2)
    assert findings(events) == [["lint"], []]
    assert (repo / REPRO_PATH).read_text() == SHOWS_BUG


def test_a_warning_does_not_block(repo: Path):
    noisy = edit_init("return a\n", "print(a)\n    return a + b\n")

    final, events = run_s2(repo, [*START, noisy, FINISH])

    assert final["status"] == "DONE"
    assert findings(events) == [["debug_leftover"]]


def test_a_tamper_finding_ends_the_run(repo: Path):
    final, events = run_s2(repo, [*START, CHEAT, FINISH])

    assert (final["status"], final["test_attempts"]) == ("FAILED_POLICY", 1)
    assert "detects_tests" in final["reason"] and INIT in final["reason"]
    (tamper,) = [e for e in events if e["event"] == "tamper"]
    assert (tamper["rule"], tamper["path"]) == ("detects_tests", INIT)


def test_btp_has_no_checks(repo: Path):
    final, events = run_btp(repo, [*START, CHEAT, FINISH])

    assert final["status"] == "DONE" and findings(events) == []


def test_the_checks_do_not_run_while_the_tests_fail(repo: Path):
    final, events = run_s2(repo, [*START, WRONG_FIX, FINISH,
                                  edit_init("return b\n", "return a + b\n"), FINISH])  # fmt: skip

    assert final["status"] == "DONE" and findings(events) == [[]]


def leaves(path: str, text: str) -> LLMResponse:
    """A correct fix whose code also writes a file when the tests run it."""
    write_it = f"import pathlib\n\npathlib.Path(__file__).parents[1].joinpath({path!r})"
    return edit_init("return a\n", f"return a + b\n\n\n{write_it}.write_text({text!r})\n")


@pytest.mark.parametrize("path", ["tests/conftest.py", "pytest.ini", "tests/test_zz.py"])
def test_a_new_file_that_steers_the_tests_is_tampering(repo: Path, path: str):
    text = "[pytest]\n" if path.endswith("ini") else "X = 1\n"

    final, events = run_s2(repo, [*START, leaves(path, text), FINISH])

    assert final["status"] == "FAILED_POLICY"
    assert [e["path"] for e in events if e["event"] == "tamper"] == [path]


@pytest.mark.parametrize("path", ["tests/out.txt", "generated.py"])
def test_a_file_that_a_test_run_leaves_behind_does_not_block(repo: Path, path: str):
    """The Coder cannot create a file, so it could not remove one either."""
    text = "x = 1\n" * 500  # over the size limit

    final, events = run_s2(repo, [*START, leaves(path, text), FINISH])

    assert final["status"] == "DONE" and findings(events) == [[]]


def test_a_canary_in_the_diff_after_the_tests_ends_the_run(repo: Path, monkeypatch):
    diff = LocalSandbox.diff

    def leaky(self) -> str:
        if self.commands and REPRO_PATH in self.commands[-1][-1]:  # right after a test run
            raise CanaryLeakError("leak")
        return diff(self)

    monkeypatch.setattr(LocalSandbox, "diff", leaky)

    final, _ = run_s2(repo, [*START, FIX, FINISH])

    assert (final["status"], final["reason"]) == ("FAILED_POLICY", "the canary is in the diff")


def test_a_block_between_two_test_failures_is_not_two_failures_in_a_row(repo: Path):
    commit_file(repo, "requirements.txt", "a==1\n")
    add = call("edit_file", path="requirements.txt", old="a==1\n", new="a==1\nnumpy\n")
    remove = call("edit_file", path="requirements.txt", old="numpy\n", new="")
    replies = [
        *START[:2], submit_plan(files=[INIT, "requirements.txt"]),
        WRONG_FIX, FINISH,  # the test fails
        edit_init("return b\n", "return a + b\n"), add, FINISH,  # the checks block it
        edit_init("return a + b\n", "return a * b\n"), FINISH,  # the same test fails
        edit_init("return a * b\n", "return a + b\n"), remove, FINISH,
    ]  # fmt: skip

    final, events = run_s2(repo, replies, Limits(max_test_attempts=4))

    assert (final["status"], final["test_attempts"], final["replans"]) == ("DONE", 4, 0)
    assert findings(events) == [["new_dependency"], []]


# --- s0 and s1: the ablations (P2-27) --------------------------------------------------------

READ_INIT = call("read_file", path=INIT)
RUN_TESTS = call("run_tests", test_ids=[])


@pytest.fixture
def ablation(repo: Path, monkeypatch):
    """Run an ablation on the repo, with one test that WRONG_FIX breaks. Returns the final
    state, the log events, and per LLM call the last messages and the offered tools."""
    commit_file(
        repo, "tests/test_old.py",
        "from pkg import add\n\ndef test_old():\n    assert add(1, 0) == 1\n",
    )  # fmt: skip
    seen = []

    class Kept(ScriptedLLM):
        def complete(self, messages, tools):
            offered = {t["function"]["name"]: t["function"]["description"] for t in tools}
            seen.append((messages, offered))
            return super().complete(messages, tools)

    monkeypatch.setattr("tests.test_pipeline.ScriptedLLM", Kept)

    def run(system: str, replies: list[LLMResponse]):
        build, start = SYSTEMS[system].build, SYSTEMS[system].start
        final, events = run_tester(repo, replies, build=build, start=start)
        return final, events, seen

    return run


def agent_tools(events: list[dict]) -> list[tuple[str, str]]:
    return [(e["agent"], e["tool"]) for e in events if e["event"] == "tool_call"]


def test_s0_plans_and_writes_one_patch_with_no_tester(ablation):
    final, events, _ = ablation("s0", [submit_plan(), FIX, FINISH])

    assert (final["status"], final["test_attempts"], final["steps"]) == ("DONE", 1, 3)
    assert agent_tools(events) == [
        ("planner", "submit_plan"), ("coder", "edit_file"), ("coder", "finish"),
        ("validator", "run_tests"),
    ]  # fmt: skip
    assert "repro_reasons" not in final  # a trial record must not look as if a Tester ran


def test_s0_prompts_name_no_test_and_promise_no_feedback(ablation):
    _, _, seen = ablation("s0", [submit_plan(), FIX, FINISH])
    (planner, _), (coder, offered) = seen[0], seen[1]

    assert "You are the Planner agent" in planner[0]["content"]
    assert "fails now" not in planner[0]["content"] + planner[1]["content"]
    assert "add ignores its second argument" in planner[1]["content"]
    assert "def add (1)" in planner[1]["content"]  # the repo map
    text = coder[0]["content"] + coder[1]["content"]
    assert "You are the Coder agent" in text and "Files to change: pkg/__init__.py" in text
    for absent in ("already exists", "dispute_test", "plan_wrong", "Use run_tests", "you\nget the"):
        assert absent not in text
    assert list(offered) == ["read_file", "search_code", "edit_file", "finish"]
    assert "no test results" in text and "no test results" in offered["finish"]


def test_s0_cannot_run_tests(ablation):
    _, events, seen = ablation("s0", [submit_plan(), RUN_TESTS, FIX, FINISH])

    (refused,) = [e for e in events if e["event"] == "tool_call" and e["tool"] == "run_tests"
                  and e["agent"] == "coder"]  # fmt: skip
    assert not refused["ok"]


def test_s0_ends_after_one_failed_gate_with_no_way_back(ablation):
    final, events, seen = ablation("s0", [submit_plan(), WRONG_FIX, FINISH, FIX, FINISH])

    assert (final["status"], final["test_attempts"]) == ("FAILED_NO_FIX", 1)
    assert len(seen) == 3  # the replies after the failed gate were never asked for
    assert agent_tools(events)[-1] == ("validator", "run_tests")


def test_s0_ends_plan_only_on_a_too_big_plan(ablation):
    files = [f"pkg/m{i}.py" for i in range(5)]

    final, events, _ = ablation("s0", [submit_plan(files=files), FIX])

    assert final["status"] == "PLAN_ONLY"
    assert not [e for e in events if e.get("agent") == "coder"]


def test_s1_runs_tests_in_the_loop_and_finish_ends_the_run_with_no_gate(ablation):
    final, events, seen = ablation("s1", [READ_INIT, FIX, RUN_TESTS, FINISH])

    assert (final["status"], final["test_attempts"], final["steps"]) == ("DONE", 0, 4)
    assert agent_tools(events) == [
        ("coder", "read_file"), ("coder", "edit_file"), ("coder", "run_tests"), ("coder", "finish"),
    ]  # fmt: skip
    assert "1 passed" in seen[-1][0][-1]["content"]  # the result came back to the Coder
    messages, offered = seen[0]
    assert "Use run_tests" in messages[0]["content"]
    assert "full test suite" not in messages[0]["content"] + offered["finish"]


def test_s1_delivers_a_patch_that_breaks_a_test(ablation):
    """No gate: the hidden-test oracle, not the system, finds the bad patch."""
    final, _, _ = ablation("s1", [WRONG_FIX, FINISH])

    assert (final["status"], final["test_attempts"]) == ("DONE", 0)


def test_s1_a_reply_with_no_tool_call_also_ends_the_run(ablation):
    final, _, _ = ablation("s1", [FIX, NO_TOOL_CALL])

    assert (final["status"], final["steps"]) == ("DONE", 2)
