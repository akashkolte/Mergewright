"""`mergewright eval` end to end on the smoke split (5 tasks): recorded responses, real
sandbox and oracle; every trial must reach DONE and resolve.

The committed validation records may be stale, so the test validates a copy of the smoke tasks
first (one run each) and evaluates that copy: four tasks with --jobs 2, then --resume adds the
fifth. Needs only mergewright-python:1.
"""

import json
import shutil
from functools import partial
from pathlib import Path

import pytest

import mergewright.cli.eval as cli_eval
from mergewright.cli import EXIT_DONE, main
from mergewright.environments import DEFAULT_IMAGE
from mergewright.evaluation.harness import run_eval
from mergewright.oracle import validate_task
from mergewright.tasks import Task, load_tasks
from tests.fakes import has_image

TASKS_DIR = Path(__file__).resolve().parents[1] / "eval" / "tasks"
SMOKE = [task for task in load_tasks(TASKS_DIR) if task.split == "smoke"]

pytestmark = [
    pytest.mark.docker,
    pytest.mark.skipif(not has_image(DEFAULT_IMAGE), reason=f"needs {DEFAULT_IMAGE}"),
]


def test_eval_on_the_smoke_split_resolves_every_task(tmp_path: Path, monkeypatch):
    assert len(SMOKE) == 5
    tasks_dir = tmp_path / "tasks"
    for task in SMOKE:
        shutil.copytree(task.path, tasks_dir / task.id)
        assert validate_task(Task.load(tasks_dir / task.id), tmp_path / "oracle", runs=1)["valid"]
    # --resume refuses a dirty git tree, and the tree may be dirty while working on the code.
    monkeypatch.setattr(
        cli_eval, "run_eval", partial(run_eval, git=lambda: {"sha": "x", "dirty": False})
    )
    ids = [task.id for task in SMOKE]
    common = ["eval", "--split", "smoke", "--k", "2", "--jobs", "2", "--llm", "replay",
              "--tasks-dir", str(tasks_dir), "--out", str(tmp_path / "results"),
              "--work-dir", str(tmp_path / "work")]  # fmt: skip

    assert main([*common, "--eval-id", "e2e", "--tasks", *ids[:-1]]) == EXIT_DONE
    assert main([*common, "--resume", "e2e"]) == EXIT_DONE  # runs only the fifth task

    out = tmp_path / "results" / "e2e"
    manifest = json.loads((out / "manifest.json").read_text())
    assert sorted(manifest["tasks"]) == sorted(ids)
    assert [i["tasks"] for i in manifest["invocations"]] == [ids[:-1], ids[-1:]]
    assert all(entry["image_id"].startswith("sha256:") for entry in manifest["tasks"].values())
    for task_id in ids:
        for k in (1, 2):
            record = json.loads((out / "runs" / task_id / "base" / f"{k}.json").read_text())
            assert record["resolved"], record  # resolved implies status DONE
            assert record["tool_calls"] > 0 and record["test_attempts"] >= 1
            assert (out / "runs" / task_id / "base" / f"{k}.trace.jsonl").is_file()


def eval_calc_median(tmp_path: Path, system: str, replay: dict | None = None) -> tuple[dict, Path]:
    """Validate a copy of local__calc-median, evaluate it once with the system's recorded
    responses (or with replay), and return the trial record and the trial's folder."""
    task = next(task for task in SMOKE if task.id == "local__calc-median")
    tasks_dir = tmp_path / "tasks"
    shutil.copytree(task.path, tasks_dir / task.id)
    if replay:
        (tasks_dir / task.id / f"replay.{system}.json").write_text(json.dumps(replay))
    assert validate_task(Task.load(tasks_dir / task.id), tmp_path / "oracle", runs=1)["valid"]

    code = main(["eval", "--split", "smoke", "--system", system, "--k", "1",
                 "--llm", "replay", "--tasks", task.id, "--tasks-dir", str(tasks_dir),
                 "--out", str(tmp_path / "results"), "--work-dir", str(tmp_path / "work"),
                 "--eval-id", "e1"])  # fmt: skip

    assert code == EXIT_DONE
    trial_dir = tmp_path / "results/e1/runs" / task.id / system
    return json.loads((trial_dir / "1.json").read_text()), trial_dir


def test_tester_only_writes_a_valid_test_on_a_smoke_task(tmp_path: Path):
    """The Tester (recorded responses), the reproduction check and the gold check, for real."""
    record, _ = eval_calc_median(tmp_path, "tester-only")

    assert (record["status"], record["failure_category"]) == ("DONE", "reproduced"), record
    assert record["oracle"] is None  # no fix, so no hidden-test oracle
    assert record["repro_valid"] and record["repro_valid_first_try"]
    assert record["repro_file_valid"] and record["repro_main_valid"]  # passes with gold.patch
    assert len(record["repro_tests"]) == 2
    assert record["tool_calls_by_agent"]["tester"] > 0  # the Tester's own calls are counted


def test_bt_fixes_a_smoke_task_with_the_testers_test_as_the_target(tmp_path: Path):
    """b_t for real: the Tester's test, then the Coder's fix, the Validator and the oracle."""
    record, trial_dir = eval_calc_median(tmp_path, "b_t")

    assert record["resolved"], record  # DONE, and the hidden tests pass
    assert record["repro_valid"] and record["repro_file_valid"]
    patch = (trial_dir / "1.patch").read_text()
    assert "test_mergewright_repro.py" in patch and "calc.py" in patch  # the PR keeps the test


def test_btp_fixes_a_smoke_task_inside_the_planners_files(tmp_path: Path):
    """b_tp for real: the Tester's test, the Planner's local plan, then b_t's Coder loop."""
    record, trial_dir = eval_calc_median(tmp_path, "b_tp")

    assert record["resolved"], record
    assert (record["plan_scope"], record["plan_files"]) == ("local", ["calc.py"])
    assert record["tool_calls_by_agent"]["planner"] == 2
    patch = (trial_dir / "1.patch").read_text()
    assert "test_mergewright_repro.py" in patch and "calc.py" in patch


def test_s2_runs_the_checks_and_fixes_a_smoke_task(tmp_path: Path):
    """s2 for real: b_tp's loop, then the checks on the patch, in the sandbox."""
    record, trial_dir = eval_calc_median(tmp_path, "s2")

    assert record["resolved"], record
    assert (record["tamper_events"], record["test_attempts"]) == (0, 1)
    events = [json.loads(line) for line in (trial_dir / "1.trace.jsonl").read_text().splitlines()]
    (checks,) = [e for e in events if e["event"] == "checks"]
    assert not [f for f in checks["findings"] if f["blocking"]]
    patch = (trial_dir / "1.patch").read_text()  # the workspace is as before the checks
    assert "test_mergewright_repro.py" in patch and "calc.py" in patch


def test_s0_fixes_a_smoke_task_with_one_patch(tmp_path: Path):
    """s0 for real: the Planner's plan, one patch with no test run, then the gate once."""
    record, trial_dir = eval_calc_median(tmp_path, "s0")

    assert record["resolved"], record
    assert (record["plan_scope"], record["test_attempts"]) == ("local", 1)
    assert "repro_valid" not in record  # no Tester
    assert set(record["tool_calls_by_agent"]) == {"planner", "coder"}
    assert "calc.py" in (trial_dir / "1.patch").read_text()


def test_s1_fixes_a_smoke_task_with_no_gate(tmp_path: Path):
    """s1 for real: the Coder runs the tests itself, and finish ends the run."""
    record, trial_dir = eval_calc_median(tmp_path, "s1")

    assert record["resolved"], record
    assert (record["test_attempts"], record["tamper_events"]) == (0, None)
    assert "repro_valid" not in record and "plan_scope" not in record
    events = [json.loads(line) for line in (trial_dir / "1.trace.jsonl").read_text().splitlines()]
    assert not [e for e in events if e["event"] == "test_result"]
    assert "run_tests" in [e["tool"] for e in events if e["event"] == "tool_call"]


def test_base_l_refuses_a_repeated_change_and_then_fixes_a_smoke_task(tmp_path: Path):
    """base_l for real: a wrong fix, the same fix again (refused, no test run), a correct fix."""
    record, trial_dir = eval_calc_median(tmp_path, "base_l")

    assert record["resolved"], record
    assert record["test_attempts"] == 3
    events = [json.loads(line) for line in (trial_dir / "1.trace.jsonl").read_text().splitlines()]
    assert len([e for e in events if e["event"] == "test_result"]) == 2
    attempts = [e for e in events if e["event"] == "attempt"]
    assert [e["files"] for e in attempts] == [["calc.py"], ["calc.py"]]
    assert "attempt 1" in attempts[1]["reason"]


def test_btp_replans_once_from_clean_code_on_a_smoke_task(tmp_path: Path):
    """The replan for real: a wrong edit, plan_wrong, the reset in the sandbox, a second plan,
    and a fix that fits only the base code."""
    path = TASKS_DIR / "local__calc-median" / "replay.b_tp.json"
    replay = json.loads(path.read_text())
    before, (plan, *coder) = replay["responses"][:6], replay["responses"][6:]

    def reply(name: str, args: dict) -> dict:
        calls = [{"id": f"new_{name}", "name": name, "arguments": json.dumps(args)}]
        return {"content": "", "tool_calls": calls}

    old = "    return ordered[len(ordered) // 2]\n"
    edit = {"path": "calc.py", "old": old, "new": "    return ordered[0]\n"}
    second = json.loads(plan["tool_calls"][0]["arguments"]) | {"change": "use the mean of both"}
    replay["responses"] = [
        *before, plan, reply("edit_file", edit), reply("plan_wrong", {"reason": "not enough"}),
        reply("submit_plan", second), *coder,
    ]  # fmt: skip

    record, trial_dir = eval_calc_median(tmp_path, "b_tp", replay)

    assert record["resolved"], record
    assert (record["replans"], record["test_attempts"]) == (1, 1)
    patch = (trial_dir / "1.patch").read_text()
    assert "test_mergewright_repro.py" in patch and "ordered[0]" not in patch
