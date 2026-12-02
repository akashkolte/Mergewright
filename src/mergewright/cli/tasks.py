"""`mergewright tasks`: import, validate, list and select eval tasks."""

from __future__ import annotations

import argparse
import sys

from mergewright.cli.common import EXIT_CONFIG, EXIT_DONE, EXIT_FAILED
from mergewright.evaluation.selection import DEV_WHERE, dev_candidates
from mergewright.oracle import validate_task, validation_state
from mergewright.sandbox import SandboxError
from mergewright.tasks import (
    Task,
    fetch_swe_rebench_row,
    fetch_swe_rebench_rows,
    import_swe_rebench,
    load_tasks,
    resolve_image_digest,
)


def tasks_command(args: argparse.Namespace) -> int:
    try:
        if args.tasks_command == "import":
            row = fetch_swe_rebench_row(args.instance_id)
            task_dir = import_swe_rebench(
                row, args.tasks_dir, args.split, resolve_digest=resolve_image_digest
            )
            print(f"imported {task_dir}")
            return EXIT_DONE
        if args.tasks_command == "select":
            rows = fetch_swe_rebench_rows(DEV_WHERE)
            candidates = dev_candidates(rows, per_repo=args.per_repo)
            print(f"{len(rows)} rows in the window; {len(candidates)} candidates", file=sys.stderr)
            print("\n".join(candidates[: args.count]))
            return EXIT_DONE
        ids = getattr(args, "ids", None)
        tasks = [Task.load(args.tasks_dir / i) for i in ids] if ids else load_tasks(args.tasks_dir)
    except SandboxError as exc:  # resolving the digest needs Docker
        print(f"error: {exc}", file=sys.stderr)
        print("Docker is required; see the README for setup.", file=sys.stderr)
        return EXIT_CONFIG
    except (LookupError, ValueError, OSError) as exc:  # not found, bad task, network, exists
        print(f"error: {exc}", file=sys.stderr)
        return EXIT_CONFIG
    if args.tasks_command == "list":
        listed = [task for task in tasks if args.split in (None, task.split)]
        for task in listed:
            print(f"{task.id}  {task.split}  {_validation_status(task)}")
        current = all(validation_state(task)[0] == "valid" for task in listed)
        return EXIT_FAILED if args.check and not current else EXIT_DONE
    if not tasks:
        print(f"error: no tasks in {args.tasks_dir}", file=sys.stderr)
        return EXIT_CONFIG
    if args.stale:
        tasks = [t for t in tasks if validation_state(t)[0] in ("not validated", "stale")]
        if not tasks:
            print("every validation record is current")
            return EXIT_DONE
    all_valid = True
    for task in tasks:
        record = validate_task(task, args.work_dir, runs=args.runs)
        all_valid &= record["valid"]
        detail = f"valid ({record['seconds']} s)" if record["valid"] else _invalid(record)
        print(f"{task.id}: {detail}", flush=True)
    return EXIT_DONE if all_valid else EXIT_FAILED


def _invalid(record: dict) -> str:
    problems = record["problems"]
    return f"INVALID, {len(problems)} problem(s), first: {problems[0]}"


def _validation_status(task: Task) -> str:
    state, record = validation_state(task)
    return f"{state} ({record['validated_at']})" if record else state
