"""The replan with evidence and the loop guards (pipeline/planning.py)."""

from pathlib import Path

import pytest

from mergewright.agent.graph import AgentDeps
from mergewright.agent.pipeline import (
    initial_planner_state,
    start_replan_step,
)
from mergewright.agent.runlog import RunLog
from mergewright.agent.tools import REPRO_TEST_FILE, Workspace
from mergewright.config import Limits
from mergewright.llm import LLMResponse, ScriptedLLM
from mergewright.sandbox import CanaryLeakError
from tests.agent.pipeline.helpers import (
    DISPUTE,
    FINISH,
    FIX,
    INIT,
    REPRO_ID,
    REPRO_PATH,
    RUN_REPRO,
    SHOWS_BUG,
    START,
    SUBMIT,
    WRONG_FIX,
    _frozen_state,
    call,
    edit_init,
    git,
    run_bt,
    run_btp,
    submit_plan,
    write,
)
from tests.fakes import LocalSandbox

PLAN_WRONG = call("plan_wrong", reason="the bug is in other.py")


PLAN_2 = submit_plan(change="add b to a, in the return statement")


@pytest.fixture
def repo2(repo: Path) -> Path:
    """The repo with a second source file, which the first plan does not name."""
    (repo / "pkg" / "other.py").write_text("X = 1\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "other")
    return repo


EDIT_OTHER = call("edit_file", path="pkg/other.py", old="X = 1", new="X = 2")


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

    monkeypatch.setattr("tests.agent.pipeline.helpers.ScriptedLLM", Kept)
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
