"""The argparse parser of the `mergewright` command: every command and its flags."""

from __future__ import annotations

import argparse
from pathlib import Path
from typing import get_args

from mergewright.environments import DEFAULT_IMAGE
from mergewright.evaluation.harness import SYSTEMS
from mergewright.evaluation.stats import RESAMPLES
from mergewright.tasks import Split

DESCRIPTION = (
    "Command line: `mergewright run ...` runs the agent; `mergewright eval ...` runs it on a "
    "split and judges it; `mergewright report ...` turns eval results into Markdown tables; "
    "`mergewright tasks ...` selects, imports, validates and lists eval tasks; "
    "`mergewright serve` runs the GitHub issue-to-PR demo server; `mergewright graph` prints "
    "the graph."
)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="mergewright", description=DESCRIPTION)
    sub = parser.add_subparsers(dest="command", required=True)

    run = sub.add_parser("run", help="run the agent on one repository and issue")
    run.add_argument("--llm", choices=["live", "replay"], required=True)
    run.add_argument("--repo", type=Path, default=Path("examples/buggy_calc"))
    run.add_argument("--issue", type=Path, default=Path("examples/inputs/buggy_calc_issue.md"))
    run.add_argument(
        "--replay-file",
        type=Path,
        default=Path("examples/inputs/buggy_calc_replay.json"),
        help="recorded model responses for --llm replay",
    )
    run.add_argument("--record", type=Path, help="save live responses to this replay file")
    run.add_argument("--runs-dir", type=Path, default=Path("runs"))
    run.add_argument(
        "--image",
        default=DEFAULT_IMAGE,
        help="Docker image the repo's tests run in (build the default: docker/python)",
    )

    ev = sub.add_parser("eval", help="run a system k times on each task of a split, then judge it")
    ev.add_argument("--split", choices=get_args(Split), required=True)
    ev.add_argument("--system", choices=sorted(SYSTEMS), default="base")
    ev.add_argument("--k", type=int, default=1, help="trials per task")
    ev.add_argument("--llm", choices=["live", "replay"], required=True)
    ev.add_argument("--tasks", nargs="+", metavar="ID", help="only these tasks of the split")
    ev.add_argument("--tasks-dir", type=Path, default=Path("eval/tasks"))
    ev.add_argument("--out", type=Path, default=Path("results"))
    ev.add_argument("--work-dir", type=Path, default=Path("runs/eval"))
    ev.add_argument("--jobs", type=int, default=1, help="trials of one task run at the same time")
    named = ev.add_mutually_exclusive_group()
    named.add_argument("--eval-id", help="the new eval's id (default: time and random suffix)")
    named.add_argument(
        "--resume", metavar="EVAL_ID", help="add the missing trials to this existing eval"
    )

    rep = sub.add_parser("report", help="Markdown tables with intervals from eval results")
    rep.add_argument("evals", nargs="+", type=Path, metavar="EVAL_DIR", help="results/<eval-id>")
    rep.add_argument("--out", type=Path, help="write the report here (default: print it)")
    rep.add_argument("--seed", type=int, default=0, help="seed of the bootstrap")
    rep.add_argument("--resamples", type=int, default=RESAMPLES, help="bootstrap resamples")

    tasks = sub.add_parser("tasks", help="import, validate and list eval tasks")
    tasks_sub = tasks.add_subparsers(dest="tasks_command", required=True)
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--tasks-dir", type=Path, default=Path("eval/tasks"))
    imp = tasks_sub.add_parser("import", parents=[common], help="import one SWE-rebench task")
    imp.add_argument("instance_id")
    imp.add_argument("--split", choices=get_args(Split), required=True)
    val = tasks_sub.add_parser(
        "validate", parents=[common], help="check tasks with the empty and gold patches"
    )
    val.add_argument("ids", nargs="*", help="task ids (default: every task)")
    val.add_argument(
        "--stale", action="store_true", help="only tasks with no record or a stale record"
    )
    val.add_argument("--runs", type=int, default=3)
    val.add_argument("--work-dir", type=Path, default=Path("runs/oracle"))
    lst = tasks_sub.add_parser("list", parents=[common], help="list tasks and validation status")
    lst.add_argument("--split", choices=get_args(Split), help="only tasks of this split")
    lst.add_argument(
        "--check",
        action="store_true",
        help="exit 1 unless every listed record is valid and current",
    )
    sel = tasks_sub.add_parser("select", help="dev candidates from SWE-rebench, in rule order")
    sel.add_argument("--count", type=int, default=30)
    sel.add_argument("--per-repo", type=int, default=1)

    srv = sub.add_parser(
        "serve", help="demo: GitHub webhooks to approved PRs (run state in memory)"
    )
    srv.add_argument("--llm", choices=["live", "replay"], required=True)
    srv.add_argument(
        "--system",
        choices=sorted(name for name, system in SYSTEMS.items() if system.fixes),
        # s2, the full Phase 2 system: a PR only after a reproduction test fails on base and
        # passes with the fix, and the checks pass (spec Section 7).
        default="s2",
    )
    srv.add_argument(
        "--replay-file",
        type=Path,
        help="recorded model responses for --llm replay (default: the system's median script)",
    )
    srv.add_argument("--host", default="127.0.0.1")
    srv.add_argument("--port", type=int, default=8080)
    srv.add_argument("--image", default=DEFAULT_IMAGE, help="Docker image the tests run in")
    srv.add_argument("--runs-dir", type=Path, default=Path("runs/github"))

    sub.add_parser("graph", help="print the workflow graph as Mermaid")
    return parser
