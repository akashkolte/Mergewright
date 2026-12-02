"""The attempt ledger and the loop guards (attempts.py, and base_l in pipeline.py): scripted
Coder replies, real pytest, no Docker, no model."""

import json
import subprocess
from pathlib import Path

import pytest

from mergewright.agent.attempts import Attempt, call_key, ledger_message, source_changes
from mergewright.agent.graph import AgentDeps, recursion_limit
from mergewright.agent.pipeline import build_base_l_graph, start_base_l
from mergewright.agent.runlog import RunLog
from mergewright.agent.tools import Workspace
from mergewright.config import Limits
from mergewright.evaluation.harness import SYSTEMS
from mergewright.llm import LLMResponse, ScriptedLLM, ToolCall
from mergewright.sandbox import CanaryLeakError
from tests.conftest import BUGGY_LINE, FIXED_LINES
from tests.fakes import LocalSandbox

# Wrong in two different ways, so each is a different diff.
WRONG_FIX = "    return ordered[len(ordered) // 2 - 1]\n"
WRONG_FIX_2 = "    return ordered[0]\n"
LEDGER = "Attempts so far"
FINISH = LLMResponse(content="fixed")  # a reply with no tool call goes to the Validator


def call(name: str, **args) -> LLMResponse:
    return LLMResponse(tool_calls=[ToolCall(id=f"c-{name}", name=name, arguments=json.dumps(args))])


def edit(old: str, new: str) -> LLMResponse:
    return call("edit_file", path="calc.py", old=old, new=new)


READ = call("read_file", path="calc.py")
RUN_TESTS = call("run_tests", test_ids=["tests/test_calc.py"])


class RecordingLLM(ScriptedLLM):
    """A ScriptedLLM that keeps the messages of each call."""

    def __init__(self, responses: list[LLMResponse]) -> None:
        super().__init__(responses)
        self.seen: list[str] = []

    def complete(self, messages, tools):
        self.seen.append(json.dumps(messages))
        return super().complete(messages, tools)


@pytest.fixture
def repo(buggy_calc: Path) -> Path:
    """buggy_calc as a git repository with no .gitignore: test runs leave __pycache__ behind."""
    (buggy_calc / ".gitignore").unlink(missing_ok=True)
    for cache in buggy_calc.rglob("__pycache__"):
        for file in cache.iterdir():
            file.unlink()
    identity = ["-c", "user.name=t", "-c", "user.email=t@example.com"]
    for args in (["init", "-q"], ["add", "-A"], [*identity, "commit", "-q", "-m", "base"]):
        subprocess.run(["git", *args], cwd=buggy_calc, check=True, capture_output=True)
    return buggy_calc


def run(repo: Path, replies: list[LLMResponse], limits: Limits | None = None, sandbox=None):
    """Run base_l on the repo. Returns the final state, the log events and the model."""
    limits = limits or Limits()
    log = RunLog(repo.parent / "run.jsonl", echo=None)
    if sandbox is None:
        sandbox = LocalSandbox(repo)
    head = subprocess.run(
        ["git", "rev-parse", "HEAD"], cwd=repo, check=True, capture_output=True, text=True
    )
    sandbox.reset(head.stdout.strip(), "")  # as the environment does at the start
    llm = RecordingLLM(replies)
    deps = AgentDeps(
        llm=llm, workspace=Workspace(repo), log=log, sandbox=sandbox, limits=limits,
    )  # fmt: skip
    final = build_base_l_graph(deps).invoke(
        start_base_l("median is wrong", repo, limits),
        config={"recursion_limit": recursion_limit(limits)},
    )
    return final, log.events(), llm


def gate_runs(events: list[dict]) -> int:
    return len([e for e in events if e["event"] == "test_result"])


# --- The ledger: pure functions ---------------------------------------------------------------


def attempt(number: int, **changes) -> Attempt:
    fields = {
        "number": number, "files": ["calc.py"], "diff_hash": "abc", "failing_tests": ["t.py::a"],
        "reason": "tests fail", "coder_note": f"note {number}", **changes,
    }  # fmt: skip
    return Attempt(**fields)


def test_no_attempts_give_no_message():
    assert ledger_message([], 1000) == ""


def test_the_message_lists_the_facts_newest_first_and_marks_the_coders_claim():
    text = ledger_message([attempt(1), attempt(2, reason="same change as attempt 1")], 2000)

    assert LEDGER in text
    assert text.index("Attempt 2") < text.index("Attempt 1")
    for fact in ("calc.py", "t.py::a", "same change as attempt 1"):
        assert fact in text
    assert "The Coder's claim (not checked): note 2" in text


def test_the_message_is_capped_and_says_so():
    many = [attempt(n, failing_tests=[f"t.py::{'x' * 80}{i}" for i in range(9)]) for n in (1, 2)]

    text = ledger_message(many, 300)

    assert len(text) <= 300
    assert "Attempt 2" in text and "Attempt 1" not in text  # the oldest is cut first
    assert "cut" in text


def test_many_failing_tests_and_a_long_note_are_shortened():
    text = ledger_message(
        [attempt(1, failing_tests=[f"t.py::t{i}" for i in range(40)], coder_note="a\nb" * 500)],
        5000,
    )

    assert "t.py::t9" in text and "t.py::t10" not in text and "30 more" in text
    assert "a\nb" not in text and len(text) < 1000


def test_call_key_ignores_argument_order_and_accepts_bad_json():
    assert call_key("t", '{"a": 1, "b": 2}') == call_key("t", '{"b": 2, "a": 1}')
    assert call_key("t", '{"a": 1}') != call_key("t", '{"a": 2}')
    assert call_key("t", '{"a": 1}') != call_key("u", '{"a": 1}')
    assert call_key("t", "{not json") == call_key("t", "{not json")
    assert call_key("t", "") == call_key("t", "{}")  # both mean "no arguments"


def test_source_changes_ignores_files_that_test_runs_create():
    edited = "diff --git a/pkg/a.py b/pkg/a.py\nindex 1..2 100644\n--- a/pkg/a.py\n+++ b/pkg/a.py\n"
    created = "diff --git a/x.pyc b/x.pyc\nnew file mode 100644\nindex 0..3\nBinary\n"

    files, digest = source_changes(edited + created)

    assert files == ["pkg/a.py"]
    assert digest == source_changes(edited)[1] != source_changes("")[1]


# --- Guard 1: an identical diff ---------------------------------------------------------------


def test_an_identical_diff_is_refused_without_running_the_tests(repo: Path):
    final, events, llm = run(repo, [edit(BUGGY_LINE, WRONG_FIX), FINISH, READ, FINISH,
                                    edit(WRONG_FIX, FIXED_LINES), FINISH])  # fmt: skip

    assert final["status"] == "DONE"
    assert final["test_attempts"] == 3  # the refusal counts
    assert gate_runs(events) == 2  # but it ran no tests
    refusal = [m["content"] for m in final["messages"] if m["role"] == "user"][-1]
    assert "attempt 1" in refusal and "test_median" in refusal  # what it repeats, and why it failed


def test_going_back_to_an_older_rejected_diff_is_refused_too(repo: Path):
    final, events, _ = run(
        repo,
        [edit(BUGGY_LINE, WRONG_FIX), FINISH, edit(WRONG_FIX, WRONG_FIX_2), FINISH,
         edit(WRONG_FIX_2, WRONG_FIX), FINISH],
    )  # fmt: skip

    assert final["status"] == "FAILED_NO_FIX" and gate_runs(events) == 2
    last = [e for e in events if e["event"] == "attempt"][-1]
    assert last["number"] == 3 and "attempt 1" in last["reason"]


def test_identical_diffs_use_up_the_attempts(repo: Path):
    final, events, _ = run(repo, [edit(BUGGY_LINE, WRONG_FIX), FINISH, FINISH, FINISH])

    assert (final["status"], final["test_attempts"]) == ("FAILED_NO_FIX", 3)
    assert "3 attempts" in final["reason"]
    assert gate_runs(events) == 1


def test_a_canary_in_the_diff_ends_the_run(repo: Path):
    class LeakySandbox(LocalSandbox):
        def diff(self) -> str:
            raise CanaryLeakError("leak")

    final, events, _ = run(repo, [FINISH], sandbox=LeakySandbox(repo))

    assert (final["status"], final["reason"]) == ("FAILED_POLICY", "the canary is in the diff")
    assert gate_runs(events) == 0


# --- Guard 2: the same tool call again ---------------------------------------------------------


def test_the_third_identical_call_ends_the_run_and_does_not_run(repo: Path):
    final, events, _ = run(repo, [READ, READ, READ, edit(BUGGY_LINE, FIXED_LINES), FINISH])

    assert (final["status"], final["steps"]) == ("FAILED_NO_FIX", 3)
    assert final["reason"].startswith("loop: read_file")
    calls = [e for e in events if e["event"] == "tool_call"]
    assert [e["ok"] for e in calls] == [True, True, False]


def test_two_identical_calls_do_not_end_the_run(repo: Path):
    final, _, _ = run(repo, [READ, READ, edit(BUGGY_LINE, FIXED_LINES), FINISH])

    assert final["status"] == "DONE"


def test_identical_calls_in_one_message_count_and_later_calls_do_not_run(repo: Path):
    read = READ.tool_calls[0]
    fix = edit(BUGGY_LINE, FIXED_LINES).tool_calls[0]

    final, _, _ = run(repo, [LLMResponse(tool_calls=[read, read, read, fix])])

    assert final["status"] == "FAILED_NO_FIX"
    assert BUGGY_LINE in (repo / "calc.py").read_text()


def test_a_successful_edit_clears_the_counts(repo: Path):
    """Edit, test, edit, test is work, not a loop (owner decision, 2026-12-01)."""
    final, _, _ = run(
        repo,
        [RUN_TESTS, edit(BUGGY_LINE, WRONG_FIX), RUN_TESTS, edit(WRONG_FIX, WRONG_FIX_2),
         RUN_TESTS, edit(WRONG_FIX_2, FIXED_LINES), RUN_TESTS, FINISH],
    )  # fmt: skip

    assert final["status"] == "DONE"


def test_a_failed_edit_does_not_clear_the_counts(repo: Path):
    bad = [edit("not in the file", "x"), edit("not there either", "x")]

    final, _, _ = run(repo, [READ, bad[0], READ, bad[1], READ])

    assert final["status"] == "FAILED_NO_FIX" and "read_file" in final["reason"]


def test_finish_is_bounded_by_the_attempts_not_by_the_loop_guard(repo: Path):
    finish = call("finish", summary="done")

    final, _, _ = run(repo, [finish, finish, finish], Limits(max_same_calls=2))

    assert (final["status"], final["test_attempts"]) == ("FAILED_NO_FIX", 3)
    assert "loop" not in final["reason"]


# --- The ledger in a run ------------------------------------------------------------------------


def test_the_ledger_is_built_from_the_run_and_shown_only_on_a_retry(repo: Path):
    final, events, llm = run(
        repo,
        [edit(BUGGY_LINE, WRONG_FIX), call("finish", summary="took the lower middle"),
         edit(WRONG_FIX, FIXED_LINES), FINISH],
    )  # fmt: skip

    assert final["status"] == "DONE"
    [record] = [e for e in events if e["event"] == "attempt"]
    assert record["number"] == 1 and record["files"] == ["calc.py"]
    assert any("test_median" in test for test in record["failing_tests"])
    assert record["coder_note"] == "took the lower middle"
    assert record["diff_hash"] == final["rejected_diffs"][0]
    assert not any(LEDGER in seen for seen in llm.seen[:2])  # not before the first attempt
    assert LEDGER in llm.seen[2] and "took the lower middle" in llm.seen[2]


def test_base_l_is_registered_and_base_keeps_its_graph():
    assert SYSTEMS["base_l"].build is build_base_l_graph
    assert SYSTEMS["base_l"].start is start_base_l
    assert SYSTEMS["base"].build is not build_base_l_graph
