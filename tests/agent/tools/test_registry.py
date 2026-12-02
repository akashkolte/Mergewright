"""The tool registry: allow-lists, argument checks, schemas (tools/registry.py)."""

import json
from pathlib import Path

import pytest

from mergewright.agent.tools import (
    CODER_TOOLS,
    TOOLS,
    Workspace,
    execute,
    run_tests_for_coder,
)
from mergewright.sandbox import ExecResult
from mergewright.testing import confirm_failures
from tests.agent.tools.helpers import FAILING_RUN
from tests.fakes import ScriptedSandbox


def test_execute_rejects_unknown_tool(buggy_calc: Path):
    result = execute("delete_repo", "{}", Workspace(buggy_calc), CODER_TOOLS)

    assert not result.ok and "unknown tool" in result.output


def test_execute_enforces_the_allow_list(buggy_calc: Path):
    result = execute("search_code", '{"pattern": "x"}', Workspace(buggy_calc), ("read_file",))

    assert not result.ok and "not allowed" in result.output


@pytest.mark.parametrize("raw_args", ["{not json", '{"pattern": 5}', "{}"])
def test_execute_rejects_invalid_arguments(buggy_calc: Path, raw_args: str):
    result = execute("search_code", raw_args, Workspace(buggy_calc), CODER_TOOLS)

    assert not result.ok and "invalid arguments" in result.output


def test_execute_refuses_unknown_arguments_and_names_the_valid_ones(buggy_calc: Path):
    # Seen in the Base traces: start_line/end_line were dropped and line 1 was read instead.
    args = json.dumps({"path": "calc.py", "start_line": 11, "end_line": 12})

    result = execute("read_file", args, Workspace(buggy_calc), CODER_TOOLS)

    assert not result.ok and "start_line" in result.output
    assert "valid arguments: path, start, end" in result.output


def test_coder_run_tests_refuses_unknown_arguments_and_never_runs():
    sandbox = ScriptedSandbox([])

    result = run_tests_for_coder(sandbox, "pytest", json.dumps({"tests": ["tests/x.py"]}), 60)

    assert not result.ok and "valid arguments: test_ids" in result.output
    assert sandbox.commands == []


def test_every_tool_refuses_unknown_arguments():
    for name, spec in TOOLS.items():  # submit_plan's Plan included
        assert spec.args_model.model_config.get("extra") == "forbid", name


def test_execute_returns_tool_errors_as_results(buggy_calc: Path):
    result = execute(
        "read_file", json.dumps({"path": "nope.py"}), Workspace(buggy_calc), CODER_TOOLS
    )

    assert not result.ok and "file not found" in result.output


def test_coder_run_tests_runs_the_chosen_ids_shell_quoted_and_lists_failures():
    still_failing = ExecResult(1, FAILING_RUN, False)
    sandbox = ScriptedSandbox([ExecResult(1, FAILING_RUN, False), still_failing])
    ids = ["tests/test_calc.py::test_median_even_length", "tests/x.py::t[a b]"]

    result = run_tests_for_coder(sandbox, "pytest -q", json.dumps({"test_ids": ids}), 60)

    chosen, rerun = sandbox.commands
    assert chosen[2].endswith(
        "pytest -q tests/test_calc.py::test_median_even_length 'tests/x.py::t[a b]'"
    )
    assert rerun[2].endswith("pytest -q tests/test_calc.py::test_median_even_length")
    assert result.ok and "5 passed, 1 failed" in result.output
    assert "- tests/test_calc.py::test_median_even_length" in result.output


def test_confirm_failures_drops_a_test_that_passes_when_re_run_alone():
    blamed = ["tests/test_slug.py::test_slug[a-1]", "(no test passed)"]
    flaky = ScriptedSandbox([ExecResult(0, "1 passed in 0.01s\n", False)])
    real = ScriptedSandbox([ExecResult(1, "FAILED tests/test_slug.py::test_slug[a-1]\n", False)])
    lost = ScriptedSandbox([ExecResult(124, "", True)])

    assert confirm_failures(flaky, "pytest", blamed, 60) == (
        ["(no test passed)"],
        ["tests/test_slug.py::test_slug[a-1]"],
    )
    assert confirm_failures(real, "pytest", blamed, 60) == (blamed, [])
    assert confirm_failures(lost, "pytest", blamed, 60) == (blamed, [])  # in doubt: failing
    assert confirm_failures(ScriptedSandbox([]), "pytest", ["(timed out)"], 60) == (
        ["(timed out)"],
        [],
    )  # nothing to re-run


def test_coder_run_tests_says_when_a_failure_was_flaky():
    sandbox = ScriptedSandbox(
        [ExecResult(1, FAILING_RUN, False), ExecResult(0, "1 passed in 0.01s\n", False)]
    )

    result = run_tests_for_coder(sandbox, "pytest", "{}", 60)

    assert result.output.startswith("No new failures.")
    assert "passed when re-run alone (flaky; ignored):\n- tests/test_calc.py" in result.output


def test_coder_run_tests_refuses_options_and_never_runs_them():
    sandbox = ScriptedSandbox([])

    result = run_tests_for_coder(sandbox, "pytest", json.dumps({"test_ids": ["-p", "x"]}), 60)

    assert not result.ok and "not a test file or node id" in result.output
    assert sandbox.commands == []


def test_run_tests_needs_the_sandbox_so_execute_refuses_it(buggy_calc: Path):
    result = execute("run_tests", "{}", Workspace(buggy_calc), CODER_TOOLS)

    assert not result.ok and "runs in the sandbox" in result.output


def test_every_tool_has_a_valid_schema():
    for name, spec in TOOLS.items():
        schema = spec.schema()
        assert schema["function"]["name"] == name
        assert schema["function"]["parameters"]["type"] == "object"
