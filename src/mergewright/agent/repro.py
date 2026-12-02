"""The reproduction check: does the Tester's test really show the bug?

The Tester (an LLM) writes one test file. This code decides if that test is good enough to
use as the target for the fix. No LLM is involved here.

A test is good when it fails on the unfixed code, every time, because of the bug:

1. Every test in the file ends as FAILED, never PASSED or ERROR, in 3 of 3 runs.
2. The failure is not a broken test: ImportError, ModuleNotFoundError and SyntaxError never
   count, and NameError or AttributeError do not count when they come from the test file.
3. Any other failure counts: a failed assert, or an exception raised in the repo's code.

See "Step 18 low-level design", decisions L3 and L4, in docs/plans/phase-2-prs.md.
"""

from __future__ import annotations

import re
import shlex
from dataclasses import dataclass

from mergewright.agent.tools import REPRO_TEST_FILE
from mergewright.sandbox import Sandbox
from mergewright.testing import parse_pytest_results

# These always mean the test cannot even run, so they never show the bug.
_BROKEN_TEST_ERRORS = ("ImportError", "ModuleNotFoundError", "SyntaxError")
# These show the bug when the repo's code raises them, and a typo when the test raises them.
_TYPO_ERRORS = ("NameError", "AttributeError")

# One failure in pytest's --tb=line output: "path/to/file.py:12: TypeError: bad value".
_CRASH_LINE = re.compile(r"^(?P<path>\S+\.py):(?P<line>\d+): (?P<message>.*)$")
# The exception type at the start of a message. A failed assert ("assert 2 == 3") has none.
_EXCEPTION_TYPE = re.compile(r"^(?:[A-Za-z_]\w*\.)*(?P<name>[A-Za-z_]\w*): ")
# A git diff is one section per file, each starting "diff --git a/<path> b/<path>".
_SECTION = re.compile(r"^diff --git ", re.MULTILINE)
_SECTION_PATH = re.compile(r"a/(?P<path>\S+) b/")


@dataclass(frozen=True)
class Failure:
    """Where one test crashed, and with which exception ("" for a failed assert)."""

    path: str
    exception: str


@dataclass(frozen=True)
class ReproResult:
    """The verdict of the check.

    reason is "ok" when valid. Otherwise it says why the test is not good enough:
    timed_out, no_tests, passes_on_base, error_not_failure, import_or_syntax, broken_test,
    unclear_output, or flaky (it failed correctly in an earlier run, but not in a later one).
    """

    valid: bool
    reason: str
    outcomes_per_run: list[dict[str, str]]  # test id -> PASSED, FAILED, ERROR, ... per run
    output: str = ""  # the last lines of the last run's output, to show the Tester on a retry


def check_reproduction(
    sandbox: Sandbox,
    base_sha: str,
    repro_patch: str,
    test_command: str,
    repro_path: str,
    timeout_s: float,
    runs: int,
) -> ReproResult:
    """Run the Tester's test file on the unfixed code `runs` times and judge it.

    The sandbox is reset once, to the base commit plus the test file. Then only the test file
    runs, by its path. A run that changes files shows up as a different result: flaky.
    """
    sandbox.reset(base_sha, repro_patch)
    # -rA lists every test's outcome; --tb=line gives one crash line per failure. Both come
    # last, so they win over the same options in the task's own test command.
    command = f"{test_command} --tb=line -rA {shlex.quote(repro_path)}"
    outcomes_per_run: list[dict[str, str]] = []
    for run in range(runs):
        # Not testing.run_tests: it keeps only the last 30 lines, and the crash lines are
        # needed in full. The command is run the same way as there.
        result = sandbox.exec(
            ["bash", "-c", f"export PYTHONDONTWRITEBYTECODE=1; {command}"], timeout_s=timeout_s
        )
        outcomes = parse_pytest_results(result.output)
        outcomes_per_run.append(outcomes)
        reason = "timed_out" if result.timed_out else judge_run(result.output, repro_path)
        if reason != "ok":
            # Correct in an earlier run, wrong now: the test does not fail the same way twice.
            reason = "flaky" if run > 0 else reason
            return ReproResult(False, reason, outcomes_per_run, _tail(result.output))
    return ReproResult(True, "ok", outcomes_per_run, _tail(result.output))


def repro_section(diff: str) -> tuple[str, str]:
    """(path, patch) of the Tester's test file in a diff of the workspace; ("", "") if absent.

    Only the test file's part of the diff is kept. Anything else a test run left behind in
    the workspace is not part of the reproduction.
    """
    for path, section in diff_sections(diff):
        if path.split("/")[-1] == REPRO_TEST_FILE:
            return path, section
    return "", ""


def diff_sections(diff: str) -> list[tuple[str, str]]:
    """(path, section) of each file in a git diff. path is "" if the header does not parse."""
    found = []
    for section in _SECTION.split(diff)[1:]:  # [0] is the text before the first section
        match = _SECTION_PATH.match(section)
        found.append((match["path"] if match else "", f"diff --git {section}"))
    return found


def _tail(output: str, lines: int = 40) -> str:
    return "\n".join(output.splitlines()[-lines:])


def judge_run(output: str, repro_path: str) -> str:
    """Judge one pytest run of the test file: "ok", or the reason it does not show the bug."""
    outcomes = parse_pytest_results(output)
    if not outcomes:
        return "no_tests"
    if any(outcome in ("PASSED", "XPASS") for outcome in outcomes.values()):
        return "passes_on_base"
    if any(outcome != "FAILED" for outcome in outcomes.values()):
        return "error_not_failure"  # an ERROR (a fixture or setup problem) or an XFAIL
    failures = crash_lines(output)
    if len(failures) != len(outcomes):
        return "unclear_output"  # one crash line per failure is expected; be safe if not
    for failure in failures:
        if failure.exception in _BROKEN_TEST_ERRORS:
            return "import_or_syntax"
        in_test_file = failure.path == repro_path or failure.path.endswith(f"/{repro_path}")
        if failure.exception in _TYPO_ERRORS and in_test_file:
            return "broken_test"
    return "ok"


def crash_lines(output: str) -> list[Failure]:
    """The failures in the FAILURES section of --tb=line output, in run order."""
    failures: list[Failure] = []
    in_section = False
    for line in output.splitlines():
        if line.startswith("="):  # a section header, such as "==== FAILURES ===="
            in_section = " FAILURES " in line
            continue
        match = _CRASH_LINE.match(line) if in_section else None
        if match:
            exception = _EXCEPTION_TYPE.match(match["message"])
            failures.append(Failure(match["path"], exception["name"] if exception else ""))
    return failures
