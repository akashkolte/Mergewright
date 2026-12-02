"""`mergewright eval`: run a system k times on each task of a split, then judge it."""

from __future__ import annotations

import argparse
import os
import sys
from collections.abc import Callable
from pathlib import Path

from mergewright.cli.common import EXIT_CONFIG, EXIT_DONE, replay_file
from mergewright.config import (
    ConfigError,
    Limits,
    Price,
    load_dotenv,
    load_live_settings,
    load_price,
)
from mergewright.evaluation.harness import EvalRefused, EvalSpec, run_eval
from mergewright.llm import LLMClient, ScriptedLLM, live_client
from mergewright.sandbox import SandboxError
from mergewright.tasks import Task, load_tasks


def run_eval_command(args: argparse.Namespace) -> int:
    limits = Limits()  # system base: the default config, frozen
    try:
        if args.k < 1 or args.jobs < 1:
            raise ConfigError("--k and --jobs must be at least 1")
        tasks = [task for task in load_tasks(args.tasks_dir) if task.split == args.split]
        if args.tasks:
            by_id = {task.id: task for task in tasks}
            unknown = [i for i in args.tasks if i not in by_id]
            if unknown:
                raise ConfigError(f"not in split {args.split}: {', '.join(unknown)}")
            tasks = [by_id[i] for i in args.tasks]
        if not tasks:
            raise ConfigError(f"no {args.split} tasks in {args.tasks_dir}")
        model, price, make_llm = _eval_llm(args.llm, args.system, tasks, limits)
        spec = EvalSpec(args.split, args.system, args.k, model, price, limits)
        out = run_eval(
            tasks, spec, make_llm, args.out, args.work_dir, eval_id=args.resume or args.eval_id,
            resume=bool(args.resume), jobs=args.jobs,
        )  # fmt: skip
    except EvalRefused as exc:
        print(f"error: the eval cannot start:\n{exc}", file=sys.stderr)
        return EXIT_CONFIG
    except (ConfigError, SandboxError, ValueError, OSError) as exc:  # SandboxError: no Docker
        print(f"error: {exc}", file=sys.stderr)
        return EXIT_CONFIG
    print(f"manifest: {out / 'manifest.json'}")
    return EXIT_DONE


def _eval_llm(
    mode: str, system: str, tasks: list[Task], limits: Limits
) -> tuple[str, Price | None, Callable[[Task], LLMClient]]:
    """The model label, its price (None: unknown) and the client for each trial."""
    if mode == "replay":
        name = replay_file(system)
        missing = [task.id for task in tasks if not (task.path / name).is_file()]
        if missing:
            raise ConfigError(f"no {name} (needed by --llm replay): {', '.join(missing)}")

        def replay(task: Task) -> LLMClient:  # a fresh script per trial
            return ScriptedLLM.from_file(task.path / name)

        return "replay", Price(0.0, 0.0), replay
    load_dotenv(Path(".env"), os.environ)
    settings = load_live_settings()

    def live(task: Task) -> LLMClient:  # one client per trial: parallel trials share no state
        return live_client(settings, timeout_s=limits.llm_timeout_s)

    return settings.model, load_price(), live
