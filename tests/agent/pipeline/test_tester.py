"""The Tester graph and its frozen-test check (pipeline/tester.py): no Docker, no model."""

import itertools
import os
import shutil
from pathlib import Path
from types import SimpleNamespace

import pytest

from mergewright.agent.pipeline import (
    frozen_test_changed,
    initial_tester_state,
)
from mergewright.agent.prompts import TESTER_SYSTEM_PROMPT
from mergewright.agent.runlog import RunLog
from mergewright.agent.tools import REPRO_TEST_FILE, Workspace
from mergewright.config import Limits
from tests.agent.pipeline.helpers import (
    PASSES,
    READ,
    REPRO_PATH,
    SHOWS_BUG,
    SUBMIT,
    _frozen_state,
    run_tester,
    write,
)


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
