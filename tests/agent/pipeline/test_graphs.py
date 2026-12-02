"""The whole pipeline graphs b_t, b_tp, s0, s1 and s2 (pipeline/graphs.py)."""

from pathlib import Path

import pytest

from mergewright.agent.pipeline import (
    build_bt_graph,
    build_s2_graph,
    initial_planner_state,
)
from mergewright.config import Limits
from mergewright.evaluation.harness import SYSTEMS
from mergewright.llm import LLMResponse, ScriptedLLM
from mergewright.sandbox import CanaryLeakError
from tests.agent.pipeline.helpers import (
    DISPUTE,
    FINISH,
    FIX,
    INIT,
    NO_TOOL_CALL,
    PASSES,
    READ,
    REPRO_PATH,
    RUN_REPRO,
    SHOWS_BUG,
    START,
    SUBMIT,
    WRONG_FIX,
    call,
    edit_init,
    git,
    run_bt,
    run_btp,
    run_tester,
    submit_plan,
    write,
)
from tests.fakes import LocalSandbox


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

    monkeypatch.setattr("tests.agent.pipeline.helpers.ScriptedLLM", Kept)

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
