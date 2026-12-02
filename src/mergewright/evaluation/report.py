"""`mergewright report`: Markdown tables from eval result folders (spec Sections 9.3, 9.4, 9.7).

Every number comes from results/<eval-id>/ (manifest.json and the per-trial records that
evaluation.py writes), so a README table is regenerated, never hand-edited. Statistics are in
stats.py. The output is deterministic for the same folders, seed and resample count: each
interval draws from its own generator, seeded with the seed.
"""

from __future__ import annotations

import json
import random
from collections import Counter
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from mergewright.evaluation.stats import (
    RESAMPLES,
    Interval,
    bootstrap_ci,
    mcnemar_exact,
    mean,
    paired_bootstrap_ci,
    pass_at_k,
    pass_hat_k,
    percentile,
    task_score,
)

# evaluation.failure_category labels, in table order; unknown labels follow, sorted.
# The runs that decline to write a fix (Phase 2). They are unresolved, and reported apart so that
# a system cannot look careful by abstaining often.
ABSTENTIONS = ("not_reproduced", "plan_only", "test_disputed")
CATEGORIES = ("resolved", "overclaim", "no_fix", *ABSTENTIONS, "budget", "policy", "infra", "error")

NOTES = (
    "Resolved: the agent ended DONE and the hidden-test oracle passed its patch. The task is "
    "the unit: a task's score is its resolved fraction over its k trials, the rate is the mean "
    "over tasks, and the 95 % interval is a percentile bootstrap over tasks.",
    "Infra: trials with an infrastructure error (spec 9.1 FAILED_INFRA) / all trials. They count "
    "as not resolved in the resolve rate. Spec 9.1 re-runs them once; this report does not.",
    "Overclaim: trials that ended DONE but failed the hidden tests / trials that ended DONE "
    "without an infra error.",
    "Abstention: trials that declined to write a fix (NOT_REPRODUCED, PLAN_ONLY, TEST_DISPUTED) "
    "/ all trials. They count as not resolved in the resolve rate.",
    "Tokens and $ per resolved: the totals over all trials / resolved trials. $ is n/a if a "
    "trial has no cost (no price configured) or no trial resolved.",
)

# Manual failure labels (spec Section 9.7): one per failed trial, in results/<eval-id>/labels.json
# as {"<task>/<system>/<k>": {"label": ..., "note": ...}}. The report ranks them; a tie keeps
# this order.
LABELS_FILE = "labels.json"
FAILURE_LABELS = (
    "localization miss", "wrong fix", "incomplete fix", "P2P regression", "environment", "budget",
    "loop", "tool misuse", "overclaim", "blocked tamper", "selection miss",
    "not reproduced", "plan only", "test disputed",
)  # fmt: skip
LABELS_NOTE = (
    "Labels: set by hand, one per failed (not resolved) trial, from results/<eval-id>/labels.json. "
    "Rows are ranked by the count over all evals in the table."
)


class ReportError(Exception):
    """The result folders cannot be reported (missing, unreadable, or not comparable)."""


@dataclass(frozen=True)
class EvalResult:
    manifest: dict[str, Any]
    trials: dict[str, list[dict[str, Any]]]  # task id -> its trial records by k; sorted ids
    labels: dict[str, str] | None = None  # trial path -> failure label; None: no labels.json

    @property
    def eval_id(self) -> str:
        return self.manifest["eval_id"]

    @property
    def system(self) -> str:
        return self.manifest["system"]

    @property
    def label(self) -> str:
        return f"{self.system} ({self.eval_id})"

    @property
    def model(self) -> str:
        """The server-reported model if there is one, else the requested one."""
        model = self.manifest["model"]
        return ", ".join(model["served"]) or model["requested"]

    @property
    def fixes(self) -> bool:
        """False for a system that writes no fix (tester-only): it has no resolve rate."""
        return self.manifest.get("fixes", True)  # evals made before Phase 2 all fix

    @property
    def has_tester(self) -> bool:
        return any("repro_valid" in record for record in self.records())

    def outcomes(self, task: str) -> list[bool]:
        return [bool(record["resolved"]) for record in self.trials[task]]

    def records(self) -> list[dict[str, Any]]:
        return [record for task in self.trials for record in self.trials[task]]

    def failed_trials(self) -> list[str]:
        """The paths (<task>/<system>/<k>) of the trials that did not resolve, by task and k."""
        return [
            f"{task}/{self.system}/{record['k']}"
            for task, records in self.trials.items()
            for record in records
            if not record["resolved"]
        ]


def load_eval(path: Path) -> EvalResult:
    """Read the manifest and every trial record of the tasks it lists."""
    try:
        manifest = json.loads((path / "manifest.json").read_text(encoding="utf-8"))
        trials = {}
        for task in sorted(manifest["tasks"]):
            files = (path / "runs" / task / manifest["system"]).glob("*.json")
            records = [json.loads(f.read_text(encoding="utf-8")) for f in files]
            if records:
                trials[task] = sorted(records, key=lambda record: record["k"])
    except (OSError, ValueError, KeyError) as exc:
        raise ReportError(f"{path}: not a readable eval result folder ({exc})") from exc
    if not trials:
        raise ReportError(f"{path}: no finished trials")
    return EvalResult(manifest, trials, _load_labels(path / LABELS_FILE))


def _load_labels(file: Path) -> dict[str, str] | None:
    """Trial path -> failure label from labels.json; None if the eval has no such file."""
    if not file.exists():
        return None
    try:
        entries = json.loads(file.read_text(encoding="utf-8"))
        labels = {trial: entry["label"] for trial, entry in entries.items()}
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
        raise ReportError(f"{file}: not a readable labels file ({exc})") from exc
    for trial, label in labels.items():
        if label not in FAILURE_LABELS:
            known = ", ".join(FAILURE_LABELS)
            raise ReportError(f"{file}: {trial}: unknown label {label!r} (known: {known})")
    return labels


@dataclass(frozen=True)
class Summary:
    rate: float
    interval: Interval
    pass_hat_k: float
    pass_at_k: float
    overclaim: float | None  # None: no trial ended DONE
    abstention: float  # share of all trials that ended in an abstention
    infra: float
    tokens_per_resolved: float | None  # None: no trial resolved
    cost_per_resolved: float | None  # None: no trial resolved, or a cost is unknown
    wall_p50: float
    wall_p95: float
    mean_steps: float | None


def summarize(ev: EvalResult, rng: random.Random, resamples: int = RESAMPLES) -> Summary:
    tasks = [ev.outcomes(task) for task in ev.trials]
    scores = [task_score(trials) for trials in tasks]
    records = ev.records()
    resolved = sum(1 for r in records if r["resolved"])
    claimed = [r for r in records if r["status"] == "DONE" and not r["infra_error"]]
    costs = [r["cost_usd"] for r in records]
    walls = [r["wall_s"] for r in records]
    steps = [r["steps"] for r in records if r["steps"] is not None]
    tokens = sum(r["tokens_in"] + r["tokens_out"] for r in records)
    overclaims = sum(1 for r in claimed if r["overclaim"])
    known_cost = resolved > 0 and None not in costs
    return Summary(
        rate=mean(scores),
        interval=bootstrap_ci(scores, rng, resamples),
        pass_hat_k=pass_hat_k(tasks),
        pass_at_k=pass_at_k(tasks),
        overclaim=overclaims / len(claimed) if claimed else None,
        abstention=sum(1 for r in records if r["failure_category"] in ABSTENTIONS) / len(records),
        infra=sum(1 for r in records if r["infra_error"]) / len(records),
        tokens_per_resolved=tokens / resolved if resolved else None,
        cost_per_resolved=sum(costs) / resolved if known_cost else None,
        wall_p50=percentile(walls, 0.5),
        wall_p95=percentile(walls, 0.95),
        mean_steps=mean(steps) if steps else None,
    )


def render(evals: Sequence[EvalResult], seed: int = 0, resamples: int = RESAMPLES) -> str:
    """The Markdown report. Evals keep the given order; a comparison's delta is B - A."""
    if len({ev.manifest["split"] for ev in evals}) > 1:
        splits = ", ".join(f"{ev.eval_id}: {ev.manifest['split']}" for ev in evals)
        raise ReportError(f"evals on different splits cannot be compared ({splits})")
    if len({ev.eval_id for ev in evals}) < len(evals):
        raise ReportError("an eval is given twice")
    lines = [
        "# Eval report",
        "",
        f"Split: {evals[0].manifest['split']}. Bootstrap: {resamples:,} resamples over tasks, "
        f"seed {seed}, 95 % percentile interval.",
        "",
    ]
    warnings = _warnings(evals)
    if warnings:
        lines += ["**Warnings**", "", *(f"- {w}" for w in warnings), ""]
    fixing = [ev for ev in evals if ev.fixes]
    if fixing:
        lines += ["## Results", "", *_results(fixing, seed, resamples), ""]
        lines += [f"- {note}" for note in NOTES] + [""]
        lines += ["## Failure categories", "", *_categories(fixing), ""]
    labeled = [ev for ev in evals if ev.labels is not None]
    if labeled:
        lines += ["## Failure labels", "", *_failure_labels(labeled), "", f"- {LABELS_NOTE}", ""]
    if len(fixing) > 1:
        lines += ["## Comparisons", "", *_comparisons(fixing, seed, resamples), ""]
    testing = [ev for ev in evals if ev.has_tester]
    if testing:
        lines += ["## Tester", "", *_tester(testing, seed, resamples), ""]
        lines += [f"- {note}" for note in TESTER_NOTES] + [""]
        lines += ["## Reproduction check reasons", "", *_repro_reasons(testing), ""]
        lines += ["## Disputes", "", *_disputes(testing), ""]
        lines += [f"- {DISPUTE_NOTE}", ""]
    lines += ["## Provenance", "", *_provenance(evals)]
    return "\n".join(lines) + "\n"


def _results(evals: Sequence[EvalResult], seed: int, resamples: int) -> list[str]:
    header = ["system", "eval", "split", "model", "tasks", "k", "resolved [95 % CI]", "pass^k",
              "pass@k", "overclaim", "abstention", "infra", "tokens / resolved", "$ / resolved",
              "wall p50 / p95", "mean steps"]  # fmt: skip
    rows = []
    for ev in evals:
        s = summarize(ev, random.Random(seed), resamples)
        rows.append([
            ev.system, ev.eval_id, ev.manifest["split"], ev.model, str(len(ev.trials)),
            str(ev.manifest["k"]), f"{_pct(s.rate)} {_interval(s.interval)}",
            _pct(s.pass_hat_k), _pct(s.pass_at_k), _pct(s.overclaim), _pct(s.abstention),
            _pct(s.infra),
            _number(s.tokens_per_resolved, "{:,.0f}"), _number(s.cost_per_resolved, "${:.4f}"),
            f"{s.wall_p50:.1f} s / {s.wall_p95:.1f} s", _number(s.mean_steps, "{:.1f}"),
        ])  # fmt: skip
    return _table(header, rows)


def _categories(evals: Sequence[EvalResult]) -> list[str]:
    counts = [Counter(r["failure_category"] for r in ev.records()) for ev in evals]
    extra = sorted({c for found in counts for c in found} - set(CATEGORIES))
    columns = [*CATEGORIES, *extra]
    pairs = zip(evals, counts, strict=True)
    rows = [[ev.label, *(str(found[c]) for c in columns)] for ev, found in pairs]
    return _table(["system (eval)", *columns], rows)


def _failure_labels(evals: Sequence[EvalResult]) -> list[str]:
    """Label counts over the failed trials, one column per eval, most frequent label first."""
    counts = [Counter(ev.labels[t] for t in ev.failed_trials() if t in ev.labels) for ev in evals]
    total = sum(counts, Counter())
    ranked = sorted(total, key=lambda label: (-total[label], FAILURE_LABELS.index(label)))
    rows = [[label, *(str(found[label]) for found in counts)] for label in ranked]
    return _table(["label", *(ev.label for ev in evals)], rows)


# The Tester's four rates (step 18a): a column name, and the test a trial must pass to count.
# A field that is missing (a trial that ended in an error) counts as not passed.
TESTER_RATES = (
    # The test showed the bug on the Tester's first try, without the retry.
    ("reproduced, 1st try", lambda r: r.get("repro_valid_first_try")),
    # The test showed the bug, on the first try or after the one retry.
    ("reproduced", lambda r: r.get("repro_valid")),
    # It showed the bug, and every test in the file passes with the gold patch.
    ("file valid", lambda r: r.get("repro_valid") and r.get("repro_file_valid")),
    # It showed the bug, and the main (first) test passes with the gold patch.
    ("main test valid", lambda r: r.get("repro_valid") and r.get("repro_main_valid")),
)
TESTER_NOTES = (
    "Reproduced: the Tester's test failed on the unfixed code, 3 of 3 runs, because of the bug "
    "(the reproduction check). 1st try: without the one retry.",
    "Valid: reproduced, and it passes once the gold patch (the developers' fix) is applied. "
    "File: every test in the file passes; main test: the first one does.",
    "Each rate is the mean over tasks of a task's share of trials; the interval is a bootstrap "
    "over tasks, as for the resolve rate. A trial with an error counts as not reproduced.",
)


def _tester(evals: Sequence[EvalResult], seed: int, resamples: int) -> list[str]:
    header = ["system (eval)", "tasks", "k", *(f"{name} [95 % CI]" for name, _ in TESTER_RATES)]
    rows = []
    for ev in evals:
        rates = [_rate(ev, passes, seed, resamples) for _, passes in TESTER_RATES]
        rows.append([ev.label, str(len(ev.trials)), str(ev.manifest["k"]), *rates])
    return _table(header, rows)


def _rate(ev: EvalResult, passes: Callable[[dict], Any], seed: int, resamples: int) -> str:
    """One rate as "40.0% [20.0, 60.0]": scored per task, like the resolve rate."""
    scores = []
    for trials in ev.trials.values():
        scores.append(task_score([bool(passes(record)) for record in trials]))
    interval = bootstrap_ci(scores, random.Random(seed), resamples)
    return f"{_pct(mean(scores))} {_interval(interval)}"


def _repro_reasons(evals: Sequence[EvalResult]) -> list[str]:
    """How the last check of each trial ended: ok, or why the test was not good enough."""
    counts = [Counter(r.get("repro_reason") or "none" for r in ev.records()) for ev in evals]
    columns = sorted({reason for found in counts for reason in found})
    pairs = zip(evals, counts, strict=True)
    rows = [[ev.label, *(str(found[c]) for c in columns)] for ev, found in pairs]
    return _table(["system (eval)", *columns], rows)


DISPUTE_NOTE = (
    "Disputes: trials where the Coder said the Tester's test is wrong (TEST_DISPUTED). Correct: "
    "the test really is wrong, that is, it fails even with the gold patch."
)


def _disputes(evals: Sequence[EvalResult]) -> list[str]:
    rows = []
    for ev in evals:
        records = ev.records()
        disputed = [r for r in records if r["status"] == "TEST_DISPUTED"]
        correct = sum(1 for r in disputed if r.get("dispute_correct"))
        rows.append(
            [ev.label, f"{len(disputed)} of {len(records)}", f"{correct} of {len(disputed)}"]
        )
    return _table(["system (eval)", "disputes", "correct"], rows)


def _comparisons(evals: Sequence[EvalResult], seed: int, resamples: int) -> list[str]:
    header = ["A", "B", "shared tasks", "Δ resolved (B − A) [95 % CI]", "verdict",
              "McNemar (A only / B only, p)"]  # fmt: skip
    rows = []
    for i, a in enumerate(evals):
        for b in evals[i + 1 :]:
            shared = sorted(set(a.trials) & set(b.trials))
            if not shared:
                rows.append([a.label, b.label, "0", "n/a", "no shared tasks", "n/a"])
                continue
            sa = [task_score(a.outcomes(t)) for t in shared]
            sb = [task_score(b.outcomes(t)) for t in shared]
            delta = mean([y - x for x, y in zip(sa, sb, strict=True)])
            lo, hi = paired_bootstrap_ci(sa, sb, random.Random(seed), resamples)
            verdict = (
                "not distinguishable" if lo <= 0 <= hi else "B higher" if lo > 0 else "B lower"
            )
            rows.append([
                a.label, b.label, str(len(shared)),
                f"{100 * delta + 0.0:+.1f} pts [{100 * lo + 0.0:+.1f}, {100 * hi + 0.0:+.1f}]",
                verdict, _mcnemar(a, b, shared),
            ])  # fmt: skip
    return _table(header, rows) + [
        "",
        '- Paired bootstrap over the tasks both evals ran; "not distinguishable": the '
        "interval contains 0.",
        "- McNemar's exact test (two-sided) needs one trial per task: only for pairs with k = 1.",
    ]


def _mcnemar(a: EvalResult, b: EvalResult, shared: list[str]) -> str:
    if not a.manifest["k"] == b.manifest["k"] == 1:
        return "n/a (k > 1)"
    test = mcnemar_exact([a.outcomes(t)[0] for t in shared], [b.outcomes(t)[0] for t in shared])
    return f"{test.only_a} / {test.only_b}, p = {test.p_value:.3g}"


def _provenance(evals: Sequence[EvalResult]) -> list[str]:
    rows = []
    for ev in evals:
        git = ev.manifest["git"]
        sha = (git["sha"] or "unknown")[:12] + (" (dirty)" if git["dirty"] else "")
        prompt = ev.manifest["prompt_hash"].removeprefix("sha256:")[:12]
        rows.append([
            ev.eval_id, ev.system, ev.model, sha, prompt, ev.manifest["started_at"],
            ev.manifest["finished_at"] or "not finished",
        ])  # fmt: skip
    return _table(["eval", "system", "model", "git", "prompts", "started", "finished"], rows)


def _warnings(evals: Sequence[EvalResult]) -> list[str]:
    warnings = []
    for ev in evals:
        expected = len(ev.manifest["tasks"]) * ev.manifest["k"]
        found = len(ev.records())
        if found != expected or not ev.manifest["finished_at"]:
            warnings.append(f"{ev.eval_id} is incomplete: {found} of {expected} trials.")
    if len({ev.model for ev in evals}) > 1:
        models = ", ".join(f"{ev.eval_id}: {ev.model}" for ev in evals)
        warnings.append(f"The evals use different models ({models}).")
    for i, a in enumerate(evals):
        for b in evals[i + 1 :]:
            changed = [
                task
                for task in sorted(set(a.trials) & set(b.trials))
                if a.manifest["tasks"][task]["fingerprint"]
                != b.manifest["tasks"][task]["fingerprint"]
            ]
            if changed:
                warnings.append(
                    f"{a.eval_id} and {b.eval_id} relied on different validations of: "
                    f"{', '.join(changed)}."
                )
    for ev in (ev for ev in evals if ev.labels is not None):
        failed = ev.failed_trials()
        unlabeled = [trial for trial in failed if trial not in ev.labels]
        if unlabeled:
            warnings.append(
                f"{ev.eval_id}: {len(unlabeled)} failed trials have no label: "
                f"{', '.join(unlabeled)}."
            )
        stray = sorted(set(ev.labels) - set(failed))
        if stray:
            warnings.append(
                f"{ev.eval_id}: {LABELS_FILE} labels trials that are not failed trials of the "
                f"eval (not counted): {', '.join(stray)}."
            )
    return warnings


def _table(header: list[str], rows: list[list[str]]) -> list[str]:
    lines = ["| " + " | ".join(header) + " |", "|" + "|".join("---" for _ in header) + "|"]
    return lines + ["| " + " | ".join(row) + " |" for row in rows]


def _pct(value: float | None) -> str:
    return "n/a" if value is None else f"{100 * value + 0.0:.1f}%"


def _interval(interval: Interval) -> str:
    lo, hi = interval
    return f"[{100 * lo + 0.0:.1f}, {100 * hi + 0.0:.1f}]"


def _number(value: float | None, form: str) -> str:
    return "n/a" if value is None else form.format(value)
