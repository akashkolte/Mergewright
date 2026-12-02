"""`mergewright report` on small synthetic result folders: no Docker, no model."""

import json
from pathlib import Path

import pytest

from mergewright.__main__ import EXIT_CONFIG, EXIT_DONE, main
from mergewright.evaluation.report import ReportError, load_eval, render

# failure category -> (status, resolved, infra_error), as evaluation.run_trial writes them
OUTCOMES = {
    "resolved": ("DONE", True, None),
    "overclaim": ("DONE", False, None),
    "no_fix": ("FAILED_NO_FIX", False, None),
    "not_reproduced": ("NOT_REPRODUCED", False, None),
    "reproduced": ("DONE", False, None),  # tester-only: a valid test, no fix
    "test_disputed": ("TEST_DISPUTED", False, None),
    "infra": ("ERROR", False, "SandboxError: daemon gone"),
}


def write_eval(
    root: Path,
    eval_id: str,
    trials: dict[str, list[str]],
    split: str = "dev",
    model: str = "m-1",
    cost: float | None = 0.01,
    walls: list[float] | None = None,
    fingerprints: dict[str, str] | None = None,
    expected_k: int | None = None,
    finished: bool = True,
    system: str = "base",
    fixes: bool | None = None,  # None: leave it out of the manifest, as before Phase 2
    extra: dict[str, list[dict]] | None = None,  # task -> more fields for each trial, by k
) -> Path:
    """An eval folder as evaluation.run_eval writes it; trials: task -> categories by k."""
    out = root / eval_id
    k = expected_k or max(len(categories) for categories in trials.values())
    wall = iter(walls or [1.0] * sum(len(c) for c in trials.values()))
    for task, categories in trials.items():
        for i, category in enumerate(categories, start=1):
            status, resolved, infra_error = OUTCOMES[category]
            record = {
                "task": task, "system": "base", "k": i, "status": status, "resolved": resolved,
                "overclaim": category == "overclaim", "infra_error": infra_error,
                "failure_category": category, "tokens_in": 1000, "tokens_out": 100,
                "cost_usd": cost, "wall_s": next(wall), "steps": 4,
                **((extra or {}).get(task, [{}] * len(categories))[i - 1]),
            }  # fmt: skip
            record["system"] = system
            trial = out / "runs" / task / system / f"{i}.json"
            trial.parent.mkdir(parents=True, exist_ok=True)
            trial.write_text(json.dumps(record))
    manifest = {
        "eval_id": eval_id, "split": split, "system": system, "k": k,
        "model": {"requested": model, "served": []}, "git": {"sha": "a" * 40, "dirty": False},
        "prompt_hash": "sha256:" + "b" * 64, "started_at": "2026-11-23T09:00:00Z",
        "finished_at": "2026-11-23T10:00:00Z" if finished else None,
        "tasks": {t: {"fingerprint": (fingerprints or {}).get(t, "sha256:f")} for t in trials},
    }  # fmt: skip
    if fixes is not None:
        manifest["fixes"] = fixes
    (out / "manifest.json").write_text(json.dumps(manifest))
    return out


def report(*paths: Path, seed: int = 0) -> str:
    return render([load_eval(path) for path in paths], seed=seed, resamples=500)


def row(text: str, first_cell: str, section: str = "") -> list[str]:
    """The cells of the table row that starts with first_cell, after the heading section."""
    lines = text[text.index(section) :].splitlines()
    line = next(line for line in lines if line.startswith(f"| {first_cell} |"))
    return [cell.strip() for cell in line.strip("|").split("|")]


def test_one_eval_gives_its_rates_costs_and_failure_counts(tmp_path: Path):
    trials = {
        "t1": ["resolved", "resolved"],
        "t2": ["resolved", "overclaim"],
        "t3": ["no_fix", "infra"],
        "t4": ["overclaim", "overclaim"],
    }
    walls = [1.0] * 7 + [11.0]
    text = report(write_eval(tmp_path, "e1", trials, walls=walls))

    cells = row(text, "base")
    assert cells[:6] == ["base", "e1", "dev", "m-1", "4", "2"]
    assert cells[6].startswith("37.5% [")  # task scores 1, 0.5, 0, 0
    # pass^k, pass@k, overclaim 3/6, abstention 0/8, infra 1/8
    assert cells[7:12] == ["25.0%", "50.0%", "50.0%", "0.0%", "12.5%"]
    assert cells[12:] == ["2,933", "$0.0267", "1.0 s / 7.5 s", "4.0"]  # 8 x 1100 tokens / 3
    counts = ["3", "3", "1", "0", "0", "0", "0", "0", "1", "0"]  # in CATEGORIES order
    assert row(text, "base (e1)") == ["base (e1)", *counts]
    assert "## Comparisons" not in text and "**Warnings**" not in text
    assert "| e1 | base | m-1 | aaaaaaaaaaaa | bbbbbbbbbbbb |" in text  # provenance


def test_abstentions_are_unresolved_and_counted_apart(tmp_path: Path):
    trials = {"t1": ["resolved", "not_reproduced"], "t2": ["not_reproduced", "no_fix"]}
    text = report(write_eval(tmp_path, "e1", trials))

    cells = row(text, "base")
    assert cells[6].startswith("25.0% [")  # an abstention is not resolved
    assert cells[10] == "50.0%"  # abstention: 2 of 4 trials
    assert row(text, "base (e1)")[4] == "2"  # the not_reproduced column


def test_the_report_is_reproducible_for_a_seed(tmp_path: Path):
    path = write_eval(tmp_path, "e1", {f"t{i}": ["resolved", "no_fix"][i % 2 :] for i in range(9)})

    assert report(path, seed=3) == report(path, seed=3)
    assert "seed 3" in report(path, seed=3) and "500 resamples" in report(path)


def test_an_unknown_cost_is_not_a_number(tmp_path: Path):
    text = report(write_eval(tmp_path, "e1", {"t1": ["resolved"]}, cost=None))

    assert row(text, "base")[13] == "n/a"


def test_identical_systems_are_not_distinguishable(tmp_path: Path):
    trials = {"t1": ["resolved"], "t2": ["no_fix"], "t3": ["resolved"]}
    a, b = write_eval(tmp_path, "a", trials), write_eval(tmp_path, "b", trials)

    cells = row(report(a, b), "base (a)", "## Comparisons")

    assert cells[2:] == ["3", "+0.0 pts [+0.0, +0.0]", "not distinguishable", "0 / 0, p = 1"]


def test_a_paired_comparison_uses_only_shared_tasks_and_mcnemar_at_k_1(tmp_path: Path):
    a = write_eval(tmp_path, "a", {f"t{i}": ["no_fix"] for i in range(12)})
    b = write_eval(tmp_path, "b", {f"t{i}": ["resolved"] for i in range(2, 12)})

    cells = row(report(a, b), "base (a)", "## Comparisons")

    assert cells[2:5] == ["10", "+100.0 pts [+100.0, +100.0]", "B higher"]
    assert cells[5] == f"0 / 10, p = {2 / 2**10:.3g}"


def test_mcnemar_needs_single_trial_pairs(tmp_path: Path):
    a = write_eval(tmp_path, "a", {"t1": ["resolved", "no_fix"], "t2": ["no_fix", "no_fix"]})
    b = write_eval(tmp_path, "b", {"t1": ["resolved", "resolved"], "t2": ["no_fix", "no_fix"]})

    cells = row(report(a, b), "base (a)", "## Comparisons")

    assert cells[3].startswith("+25.0 pts") and cells[5] == "n/a (k > 1)"


def test_warnings_name_model_validation_and_missing_trial_differences(tmp_path: Path):
    a = write_eval(tmp_path, "a", {"t1": ["resolved"], "t2": ["resolved"]})
    b = write_eval(
        tmp_path, "b", {"t1": ["resolved"], "t2": ["no_fix"]}, model="m-2",
        fingerprints={"t2": "sha256:new"}, expected_k=2, finished=False,
    )  # fmt: skip

    text = report(a, b)

    assert "- b is incomplete: 2 of 4 trials." in text
    assert "- The evals use different models (a: m-1, b: m-2)." in text
    assert "- a and b relied on different validations of: t2." in text


def test_evals_on_different_splits_or_given_twice_are_refused(tmp_path: Path):
    a = write_eval(tmp_path, "a", {"t1": ["resolved"]})
    b = write_eval(tmp_path, "b", {"t1": ["resolved"]}, split="smoke")

    with pytest.raises(ReportError, match="different splits"):
        report(a, b)
    with pytest.raises(ReportError, match="twice"):
        report(a, a)
    with pytest.raises(ReportError, match="not a readable eval result folder"):
        load_eval(tmp_path / "missing")


def test_the_cli_writes_the_report_or_fails_clearly(tmp_path: Path, capsys):
    path = write_eval(tmp_path, "e1", {"t1": ["resolved"]})
    out = tmp_path / "report.md"

    assert main(["report", str(path), "--out", str(out), "--seed", "1", "--resamples", "50"]) == 0
    assert "seed 1" in out.read_text() and f"report: {out}" in capsys.readouterr().out
    assert main(["report", str(tmp_path / "nope")]) == EXIT_CONFIG
    assert "not a readable eval result folder" in capsys.readouterr().err
    assert main(["report", str(path)]) == EXIT_DONE
    assert capsys.readouterr().out.startswith("# Eval report\n")


def repro_record(valid: bool, first: bool = True, file: bool = True, main: bool = True) -> dict:
    """The Tester's fields of one trial record (evaluation.repro_fields)."""
    return {
        "repro_valid": valid, "repro_valid_first_try": valid and first,
        "repro_file_valid": file if valid else None, "repro_main_valid": main if valid else None,
        "repro_reason": "ok" if valid else "passes_on_base",
    }  # fmt: skip


def test_a_tester_only_eval_shows_the_tester_table_and_no_resolve_rate(tmp_path: Path):
    trials = {"t1": ["reproduced", "reproduced"], "t2": ["not_reproduced", "reproduced"]}
    extra = {
        "t1": [
            repro_record(True),
            repro_record(True, file=False),
        ],  # 2nd: an edge test fails with gold
        "t2": [repro_record(False), repro_record(True, first=False)],  # 2nd: valid after the retry
    }
    path = write_eval(tmp_path, "e1", trials, system="tester-only", fixes=False, extra=extra)

    text = report(path)

    assert "## Results" not in text and "## Failure categories" not in text
    cells = row(text, "tester-only (e1)", "## Tester")
    assert cells[1:3] == ["2", "2"]  # tasks, k
    # Per task, then the mean over tasks: 1st try (1 + 0) / 2, reproduced (1 + 0.5) / 2,
    # file valid (0.5 + 0.5) / 2, main test valid (1 + 0.5) / 2.
    rates = [cell.split(" ")[0] for cell in cells[3:]]
    assert rates == ["50.0%", "75.0%", "50.0%", "75.0%"]
    assert row(text, "tester-only (e1)", "## Reproduction check reasons")[1:] == ["3", "1"]


def test_a_base_eval_has_no_tester_table(tmp_path: Path):
    text = report(write_eval(tmp_path, "e1", {"t1": ["resolved"]}))

    assert "## Tester" not in text


def test_the_report_counts_disputes_and_how_many_were_right(tmp_path: Path):
    trials = {"t1": ["test_disputed", "resolved"], "t2": ["test_disputed", "no_fix"]}
    extra = {
        "t1": [{**repro_record(True), "dispute_correct": True}, repro_record(True)],
        "t2": [{**repro_record(True), "dispute_correct": False}, repro_record(True)],
    }
    text = report(write_eval(tmp_path, "e1", trials, system="b_t", extra=extra))

    assert row(text, "b_t (e1)", "## Disputes")[1:] == ["2 of 4", "1 of 2"]


def write_labels(path: Path, labels: dict[str, str]) -> None:
    """labels.json as a person writes it: trial path -> label and note."""
    entries = {trial: {"label": label, "note": "why"} for trial, label in labels.items()}
    (path / "labels.json").write_text(json.dumps(entries))


def test_failure_labels_are_ranked_per_eval_from_each_eval_folder(tmp_path: Path):
    a = write_eval(tmp_path, "a", {"t1": ["no_fix", "overclaim"], "t2": ["no_fix", "resolved"]})
    b = write_eval(tmp_path, "b", {"t1": ["no_fix", "no_fix"], "t2": ["resolved", "resolved"]})
    write_labels(a, {"t1/base/1": "loop", "t1/base/2": "wrong fix", "t2/base/1": "wrong fix"})
    write_labels(b, {"t1/base/1": "loop", "t1/base/2": "loop"})

    text = report(a, b)

    section = text[text.index("## Failure labels") :]
    assert section.index("| loop |") < section.index("| wrong fix |")  # 3 before 2
    assert row(text, "label", "## Failure labels") == ["label", "base (a)", "base (b)"]
    assert row(text, "loop", "## Failure labels")[1:] == ["1", "2"]
    assert row(text, "wrong fix", "## Failure labels")[1:] == ["2", "0"]
    assert "**Warnings**" not in text


def test_labels_only_add_their_section(tmp_path: Path):
    path = write_eval(tmp_path, "e1", {"t1": ["resolved", "no_fix"]})
    before = report(path)
    write_labels(path, {"t1/base/2": "budget"})

    after = report(path)

    start = after.index("## Failure labels")
    end = after.index("## Provenance")
    assert after[:start] + after[end:] == before
    assert "## Failure labels" not in before


def test_an_unknown_label_or_a_bad_labels_file_is_refused(tmp_path: Path):
    path = write_eval(tmp_path, "e1", {"t1": ["no_fix"]})
    write_labels(path, {"t1/base/1": "bad luck"})

    with pytest.raises(ReportError, match="t1/base/1: unknown label 'bad luck'"):
        load_eval(path)
    (path / "labels.json").write_text('{"t1/base/1": "loop"}')  # no object with a label
    with pytest.raises(ReportError, match="not a readable labels file"):
        load_eval(path)


def test_unlabeled_failures_and_stray_labels_are_warned_about(tmp_path: Path):
    path = write_eval(tmp_path, "e1", {"t1": ["no_fix", "resolved"], "t2": ["infra", "overclaim"]})
    write_labels(path, {"t2/base/1": "environment", "t1/base/2": "loop", "t9/base/1": "loop"})

    text = report(path)

    assert "- e1: 2 failed trials have no label: t1/base/1, t2/base/2." in text
    assert "(not counted): t1/base/2, t9/base/1." in text
    assert row(text, "environment", "## Failure labels")[1:] == ["1"]
    assert "| loop |" not in text
