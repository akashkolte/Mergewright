"""Run pytest in the sandbox and decide what its results mean.

This is verdict code: the oracle and the validation records depend on it, and
oracle.fingerprint() hashes this file. It is kept apart from tools.py so that adding or
changing an agent tool does not make every task's validation record stale. Change it only on
purpose, and re-validate the tasks after any change.
"""

from __future__ import annotations

import re
import shlex
from dataclasses import dataclass, field

from mergewright.sandbox import Sandbox

# Directories that are never part of a repository's code: skipped when the workspace is walked
# (search_code) and when a local task's repo is copied (environments.py, also verdict code).
SKIP_DIRS = {".git", "__pycache__", ".pytest_cache", ".venv", "node_modules"}
RESULT_WORDS = ("PASSED", "FAILED", "ERROR", "XFAIL", "XPASS")  # pytest short summary outcomes


@dataclass
class TestReport:
    __test__ = False  # not a pytest test class

    passed: bool  # pytest exited 0
    num_passed: int = 0
    num_failed: int = 0
    num_errors: int = 0
    failures: list[str] = field(default_factory=list)  # FAILED test ids
    errors: list[str] = field(default_factory=list)  # ERROR ids: setup or collection errors
    results: dict[str, str] = field(default_factory=dict)  # test id -> outcome (see below)
    timed_out: bool = False
    exit_code: int = 0
    canary_leaked: bool = False
    log_tail: str = ""


# --continue-on-collection-errors: a test file that cannot be imported (a missing optional
# dependency in a task image, say) must not stop the rest of the suite from running.
DEFAULT_TEST_COMMAND = (
    "python -m pytest -q -rfE -p no:cacheprovider --continue-on-collection-errors"
)


def run_tests(sandbox: Sandbox, command: str, timeout_s: float = 60.0) -> TestReport:
    """Run the test command in the sandbox and summarise pytest's output.

    Bytecode and the pytest cache are off, so test runs never add files to the diff.
    """
    result = sandbox.exec(
        ["bash", "-c", f"export PYTHONDONTWRITEBYTECODE=1; {command}"], timeout_s=timeout_s
    )
    if result.timed_out:
        return TestReport(
            passed=False,
            timed_out=True,
            exit_code=result.exit_code,
            canary_leaked=result.canary_leaked,
            log_tail=f"timed out after {timeout_s}s",
        )
    output = result.output

    def count(word: str) -> int:
        match = re.search(rf"(\d+) {word}", output)
        return int(match.group(1)) if match else 0

    results = parse_pytest_results(output)
    return TestReport(
        passed=result.exit_code == 0,
        num_passed=count("passed"),
        num_failed=count("failed"),
        num_errors=count("error"),
        failures=[test for test, outcome in results.items() if outcome == "FAILED"],
        errors=[test for test, outcome in results.items() if outcome == "ERROR"],
        results=results,
        exit_code=result.exit_code,
        canary_leaked=result.canary_leaked,
        # With -rA the summary ends in one PASSED line per test, which says nothing to a reader.
        log_tail="\n".join(
            [line for line in output.strip().splitlines() if not line.startswith("PASSED ")][-30:]
        ),
    )


def parse_pytest_results(output: str) -> dict[str, str]:
    """Test id -> outcome (PASSED, FAILED, ERROR, XFAIL, XPASS) from pytest's short summary.

    Only the outcomes pytest was asked to list appear: `-rA` lists all, `-rfE` only failures
    and errors. A later line for the same id wins (an ERROR at teardown after PASSED).
    """
    results: dict[str, str] = {}
    for line in output.splitlines():
        word, _, rest = line.partition(" ")
        # "ERROR    logger:file.py:10 message" is a captured log line (level padded), not a test.
        if word in RESULT_WORDS and rest and not rest[0].isspace():
            results[_strip_message(rest)] = word
    return results


def _strip_message(rest: str) -> str:
    """'tests/x.py::t[a - b] - AssertionError' -> 'tests/x.py::t[a - b]' (brackets aware)."""
    depth = 0
    for i, char in enumerate(rest):
        depth += char == "["
        depth -= char == "]"
        if depth == 0 and rest.startswith(" - ", i):
            return rest[:i]
    return rest.strip()


def confirm_failures(
    sandbox: Sandbox, command: str, problems: list[str], timeout_s: float
) -> tuple[list[str], list[str]]:
    """Re-run the tests the gate blamed, alone, once: (still failing, flaky).

    A test that passes on the re-run is flaky (base attempt 1: textual's slug tests fail a
    different subset on every run of unchanged code) and does not block DONE. Conservative: a
    test counts as passed only when pytest exits 0 or lists it as PASSED; a timeout, an id
    pytest cannot select, or any other doubt keeps it failing. Markers such as "(timed out)"
    are not tests and are kept. Trade-off: a regression that shows only in the full suite's
    order is missed; the hidden-test oracle still judges the fix.
    """
    ids = [problem for problem in problems if not problem.startswith("(")]
    if not ids:
        return problems, []
    rerun = run_tests(sandbox, f"{command} {shlex.join(ids)}", timeout_s=timeout_s)
    if rerun.timed_out:
        return problems, []
    passed = (
        set(ids) if rerun.exit_code == 0 else {t for t in ids if rerun.results.get(t) == "PASSED"}
    )
    return [p for p in problems if p not in passed], [t for t in ids if t in passed]


def gate(report: TestReport, known_failing: frozenset[str] = frozenset()) -> list[str]:
    """What still blocks DONE: a regression check; empty when the run is good enough.

    known_failing are the FAILED and ERROR ids seen at base (an environment gap in the task
    image, say): they are ignored, so the gate asks only that nothing that worked at base
    breaks. Whether the bug is fixed is the hidden-test oracle's verdict, not the gate's.
    """
    if report.timed_out:
        return ["(timed out)"]
    problems = [t for t in report.failures + report.errors if t not in known_failing]
    if problems:
        return problems
    if report.exit_code not in (0, 1):
        return [f"(pytest exited {report.exit_code})"]
    if report.num_passed == 0:
        return ["(no test passed)"]
    return []
