"""The run_tests tool and pytest result parsing (tools/run_tests.py, testing.py)."""

from mergewright.agent.tools import (
    run_tests_for_coder,
)
from mergewright.sandbox import ExecResult
from mergewright.testing import gate, parse_pytest_results, run_tests
from tests.agent.tools.helpers import FAILING_RUN
from tests.fakes import ScriptedSandbox

COLLECTION_ERRORS_RUN = """\
E   ModuleNotFoundError: No module named 'flask'
=========================== short test summary info ============================
ERROR tests/test_plugin_flask.py
ERROR tests/test_spec.py
12 passed, 2 errors in 4.56s
"""


def scripted(output: str, exit_code: int, **kwargs) -> ScriptedSandbox:
    return ScriptedSandbox([ExecResult(exit_code, output, False, **kwargs)])


def test_run_tests_runs_the_command_in_the_sandbox_without_cache_writes():
    sandbox = scripted("6 passed in 0.01s\n", 0)

    run_tests(sandbox, "python -m pytest -q", timeout_s=42)

    (argv,) = sandbox.commands
    assert argv[:2] == ["bash", "-c"]
    assert "PYTHONDONTWRITEBYTECODE=1" in argv[2] and argv[2].endswith("python -m pytest -q")


def test_run_tests_reports_the_failing_test():
    report = run_tests(scripted(FAILING_RUN, 1), "pytest")

    assert not report.passed
    assert (report.num_passed, report.num_failed) == (5, 1)
    assert report.failures == ["tests/test_calc.py::test_median_even_length"]
    assert report.errors == []
    assert report.results == {"tests/test_calc.py::test_median_even_length": "FAILED"}


def test_parse_pytest_results_strips_messages_but_not_bracketed_ids():
    log = """\
PASSED tests/test_a.py::test_ok
PASSED tests/test_a.py::test_param[x - y]
FAILED tests/test_a.py::test_param[a - b] - AssertionError: 1 - 2
ERROR tests/test_b.py - ModuleNotFoundError: No module named 'flask'
XFAIL tests/test_a.py::test_known
1 failed, 2 passed, 1 xfailed, 1 error in 0.10s
"""

    assert parse_pytest_results(log) == {
        "tests/test_a.py::test_ok": "PASSED",
        "tests/test_a.py::test_param[x - y]": "PASSED",
        "tests/test_a.py::test_param[a - b]": "FAILED",
        "tests/test_b.py": "ERROR",
        "tests/test_a.py::test_known": "XFAIL",
    }


def test_run_tests_reports_a_pass():
    report = run_tests(scripted("6 passed in 0.01s\n", 0), "pytest")

    assert report.passed and (report.num_passed, report.num_failed) == (6, 0)


def test_run_tests_keeps_collection_errors_apart_from_failures():
    report = run_tests(scripted(COLLECTION_ERRORS_RUN, 1), "pytest")

    assert report.errors == ["tests/test_plugin_flask.py", "tests/test_spec.py"]
    assert report.failures == [] and report.num_passed == 12 and report.num_errors == 2


def test_gate_ignores_failures_and_errors_known_at_base_and_nothing_else():
    known = frozenset({"tests/test_plugin_flask.py", "tests/test_spec.py"})
    errors_only = run_tests(scripted(COLLECTION_ERRORS_RUN, 1), "pytest")
    failing = run_tests(scripted(FAILING_RUN, 1), "pytest")

    assert gate(errors_only, known) == []
    assert gate(errors_only, frozenset()) == ["tests/test_plugin_flask.py", "tests/test_spec.py"]
    assert gate(failing, known) == ["tests/test_calc.py::test_median_even_length"]
    assert gate(failing, frozenset({"tests/test_calc.py::test_median_even_length"})) == []


def test_parse_ignores_captured_log_lines_and_the_tail_drops_passed_lines():
    output = (
        "ERROR    pkg.helper:helper.py:101 A template error occured\n"
        "PASSED tests/test_a.py::test_ok\n"
        "1 passed in 0.01s\n"
    )

    report = run_tests(scripted(output, 0), "pytest")

    assert report.results == {"tests/test_a.py::test_ok": "PASSED"} and report.errors == []
    assert "PASSED tests/test_a.py::test_ok" not in report.log_tail
    assert "1 passed in 0.01s" in report.log_tail


def test_coder_run_tests_says_pass_and_finish_even_with_pytest_exit_code_1():
    # Seen in pilot 4: pytest exited 1 with nothing failed; the model read it as a failure.
    result = run_tests_for_coder(scripted("38 passed in 2.1s\n", 1), "pytest", "{}", 60)

    assert result.output.startswith("All selected tests passed. 38 passed, 0 failed, 0 errors.")
    assert "call finish" in result.output and "exit code" not in result.output


def test_coder_run_tests_marks_failures_that_were_there_at_base():
    known = frozenset({"tests/test_calc.py::test_median_even_length"})

    result = run_tests_for_coder(scripted(FAILING_RUN, 1), "pytest", "{}", 60, known)

    assert result.output.startswith("No new failures.")
    assert "Already failing before your change (not caused by you):\n- tests/test_calc.py" in (
        result.output
    )


def test_gate_fails_when_no_test_ran():
    report = run_tests(scripted(COLLECTION_ERRORS_RUN.replace("12 passed, ", ""), 1), "pytest")

    assert gate(report, frozenset(report.errors)) == ["(no test passed)"]


def test_run_tests_timeout_is_a_result_not_an_exception():
    sandbox = ScriptedSandbox([ExecResult(124, "", True)])

    report = run_tests(sandbox, "pytest", timeout_s=1)

    assert report.timed_out and not report.passed
    assert gate(report, frozenset()) == ["(timed out)"]


def test_run_tests_passes_on_the_canary_flag():
    report = run_tests(scripted("[REDACTED:canary]\n1 passed\n", 0, canary_leaked=True), "pytest")

    assert report.canary_leaked
