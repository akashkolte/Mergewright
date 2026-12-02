"""`mergewright report`: Markdown tables from eval results."""

from __future__ import annotations

import argparse
import sys

from mergewright.cli.common import EXIT_CONFIG, EXIT_DONE
from mergewright.evaluation.report import ReportError, load_eval, render


def report_command(args: argparse.Namespace) -> int:
    try:
        if args.resamples < 1:
            raise ReportError("--resamples must be at least 1")
        report = render([load_eval(path) for path in args.evals], args.seed, args.resamples)
        if args.out:
            args.out.write_text(report, encoding="utf-8")
    except (ReportError, OSError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return EXIT_CONFIG
    print(f"report: {args.out}" if args.out else report, end="\n" if args.out else "")
    return EXIT_DONE
