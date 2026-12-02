"""The `mergewright` command line. `main` picks the command; each command has its own module."""

from __future__ import annotations

from mergewright.cli.common import EXIT_CONFIG, EXIT_DONE, EXIT_FAILED
from mergewright.cli.eval import run_eval_command
from mergewright.cli.graph import graph_command
from mergewright.cli.parser import build_parser
from mergewright.cli.report import report_command
from mergewright.cli.run import run_command
from mergewright.cli.serve import serve_command
from mergewright.cli.tasks import tasks_command

__all__ = ["EXIT_CONFIG", "EXIT_DONE", "EXIT_FAILED", "main"]


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if args.command == "tasks":
        return tasks_command(args)
    if args.command == "eval":
        return run_eval_command(args)
    if args.command == "report":
        return report_command(args)
    if args.command == "serve":
        return serve_command(args)
    return run_command(args) if args.command == "run" else graph_command()
