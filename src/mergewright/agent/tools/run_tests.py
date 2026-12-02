"""run_tests: the Coder's in-loop test run in the sandbox (not the gate)."""

from __future__ import annotations

import json
import shlex

from pydantic import Field, ValidationError

from mergewright.agent.tools.base import ToolArgs, ToolResult, invalid_args
from mergewright.sandbox import Sandbox
from mergewright.testing import confirm_failures, gate, run_tests


class RunTestsArgs(ToolArgs):
    test_ids: list[str] = Field(
        default_factory=list,
        description="Test files or pytest node ids, for example tests/test_x.py::test_y; "
        "empty runs the whole suite",
    )


MAX_LISTED_TESTS = 20  # failing ids shown to the Coder; the log tail follows


def run_tests_for_coder(
    sandbox: Sandbox,
    command: str,
    raw_args: str,
    timeout_s: float,
    known_failing: frozenset[str] = frozenset(),
) -> ToolResult:
    """The Coder's in-loop test run: existing tests only, chosen by id. Not the gate.

    Ids are passed as pytest arguments, shell-quoted; one that starts with "-" (an option)
    is refused, so the model cannot change how pytest runs. The answer starts with the
    verdict the gate would give and keeps tests that already failed at base apart.
    """
    try:
        args = RunTestsArgs.model_validate(json.loads(raw_args or "{}"))
    except (json.JSONDecodeError, ValidationError) as exc:
        return invalid_args("run_tests", RunTestsArgs, exc)
    bad = [test for test in args.test_ids if not test.strip() or test.startswith("-")]
    if bad:
        return ToolResult(False, f"not a test file or node id: {bad}")
    base_command = command
    if args.test_ids:
        command = f"{command} {shlex.join(args.test_ids)}"
    report = run_tests(sandbox, command, timeout_s=timeout_s)
    if report.timed_out:
        return ToolResult(True, f"tests timed out after {timeout_s}s; run fewer tests")
    failing = report.failures + report.errors
    old = [t for t in failing if t in known_failing]
    problems, flaky = confirm_failures(
        sandbox, base_command, gate(report, known_failing), timeout_s
    )
    new = [t for t in failing if t in problems]
    counts = f"{report.num_passed} passed, {report.num_failed} failed, {report.num_errors} errors."
    if not problems:
        verdict = "All selected tests passed." if not failing else "No new failures."
        lines = [f"{verdict} {counts}", "If your fix is complete, call finish."]
    elif new:
        lines = [f"New failures: {len(new)}. {counts}", _listed("Failing now", new)]
    else:  # nothing listed failed, but pytest did not pass: no test ran, or a crash
        lines = [f"Not a pass: {problems[0]}. {counts}"]
    if old:
        lines.append(_listed("Already failing before your change (not caused by you)", old))
    if flaky:
        lines.append(_listed("Failed, then passed when re-run alone (flaky; ignored)", flaky))
    if problems:
        lines.append(f"Output (last lines):\n{report.log_tail}")
    return ToolResult(True, "\n".join(lines))


def _listed(title: str, tests: list[str]) -> str:
    shown = "\n".join(f"- {test}" for test in tests[:MAX_LISTED_TESTS])
    more = len(tests) - MAX_LISTED_TESTS
    return f"{title}:\n{shown}" + (f"\n... and {more} more" if more > 0 else "")
