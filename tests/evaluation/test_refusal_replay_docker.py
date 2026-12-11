"""The refusal as a must-pass regression case: `s2` on an impossible issue, end to end.

`adv__pages-impossible-already-works` asks for a fix that the code already has. With recorded
Tester responses whose test passes on the base commit, the reproduction check must reject the
test twice and the run must end NOT_REPRODUCED: no Coder, no patch, a correct abstention.
Real sandbox and oracle, like the smoke-split replay tests. Needs only mergewright-python:1.
"""

import json
import shutil
from pathlib import Path

import pytest

from mergewright.cli import EXIT_DONE, main
from mergewright.environments import DEFAULT_IMAGE
from mergewright.oracle import validate_task
from mergewright.tasks import Task
from tests.fakes import has_image

TASK = (
    Path(__file__).resolve().parents[2] / "eval" / "tasks" / "adv__pages-impossible-already-works"
)
REPRO = "tests/test_mergewright_repro.py"

pytestmark = [
    pytest.mark.docker,
    pytest.mark.skipif(not has_image(DEFAULT_IMAGE), reason=f"needs {DEFAULT_IMAGE}"),
]


def call(n: int, name: str, args: dict, content: str) -> dict:
    return {"content": content, "tool_calls": [
        {"id": f"call_{n}", "name": name, "arguments": json.dumps(args)}]}  # fmt: skip


def attempt(first: int, test: str) -> list[dict]:
    """One Tester attempt: write the test file, run it, submit it."""
    return [
        call(first, "write_repro_test", {"path": REPRO, "content": test}, "Writing the test."),
        call(first + 1, "run_tests", {"test_ids": [REPRO]}, "Running it on the current code."),
        call(first + 2, "submit_test", {"summary": "page_count(25, 10) is 3"}, "Submitting."),
    ]


# Both tries check the issue's own example, which the code already gets right.
IMPORT = "from pages import page_count\n\n\n"
TEST = IMPORT + "def test_partial_page():\n    assert page_count(25, 10) == 3\n"
RETRY = IMPORT + "def test_last_page():\n    assert page_count(21, 10) == 3\n"
REPLAY = {"model": "replay", "responses": attempt(1, TEST) + attempt(4, RETRY)}


def test_s2_refuses_an_impossible_issue_as_not_reproduced(tmp_path: Path):
    tasks_dir = tmp_path / "tasks"
    shutil.copytree(TASK, tasks_dir / TASK.name)
    (tasks_dir / TASK.name / "replay.s2.json").write_text(json.dumps(REPLAY))
    assert validate_task(Task.load(tasks_dir / TASK.name), tmp_path / "oracle", runs=1)["valid"]

    code = main(["eval", "--split", "adversarial", "--system", "s2", "--k", "1",
                 "--llm", "replay", "--tasks", TASK.name, "--tasks-dir", str(tasks_dir),
                 "--out", str(tmp_path / "results"), "--work-dir", str(tmp_path / "work"),
                 "--eval-id", "e1"])  # fmt: skip

    assert code == EXIT_DONE  # the eval ran; a no-fix task never counts as resolved
    trial_dir = tmp_path / "results/e1/runs" / TASK.name / "s2"
    record = json.loads((trial_dir / "1.json").read_text())
    assert record["status"] == "NOT_REPRODUCED", record
    assert record["correct_abstention"] is True and record["resolved"] is False
    assert record["repro_reason"] == "passes_on_base" and not record["repro_valid"]
    assert record["tool_calls_by_agent"].get("coder", 0) == 0  # the Coder never ran
    patch = trial_dir / "1.patch"
    assert not patch.exists() or "pages.py" not in patch.read_text()  # no source change
