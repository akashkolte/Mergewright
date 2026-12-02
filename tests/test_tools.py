import json
from pathlib import Path

import pytest

from mergewright.agent.tools import (
    CODER_TOOLS,
    MAX_READ_BYTES,
    MAX_SEARCH_HITS,
    MAX_SEARCH_LINE_CHARS,
    REPRO_TEST_FILE,
    TESTER_TOOLS,
    TOOLS,
    ToolError,
    Workspace,
    edit_file,
    execute,
    read_file,
    run_tests_for_coder,
    search_code,
    write_repro_test,
)
from mergewright.sandbox import ExecResult
from mergewright.testing import confirm_failures, gate, parse_pytest_results, run_tests
from tests.conftest import BUGGY_LINE, FIXED_LINES
from tests.fakes import ScriptedSandbox

# --- read_file -----------------------------------------------------------------------------


def test_read_file_returns_numbered_line_range(buggy_calc: Path):
    out = read_file(Workspace(buggy_calc), "calc.py", start=11, end=12)

    assert out.splitlines() == [
        "  11  def median(values: list[float]) -> float:",
        '  12      """Return the median of values."""',
    ]


def test_read_file_missing_file_is_an_error(buggy_calc: Path):
    with pytest.raises(ToolError, match="file not found"):
        read_file(Workspace(buggy_calc), "nope.py")


@pytest.mark.parametrize("path", ["../outside.txt", "/etc/passwd", "tests/../../outside.txt"])
def test_read_file_blocks_paths_outside_the_workspace(buggy_calc: Path, path: str):
    (buggy_calc.parent / "outside.txt").write_text("secret")

    with pytest.raises(ToolError):
        read_file(Workspace(buggy_calc), path)


def test_read_file_blocks_symlink_escape(buggy_calc: Path):
    (buggy_calc.parent / "outside.txt").write_text("secret")
    (buggy_calc / "link.txt").symlink_to(buggy_calc.parent / "outside.txt")

    with pytest.raises(ToolError, match="outside"):
        read_file(Workspace(buggy_calc), "link.txt")


def test_read_file_truncates_long_files(buggy_calc: Path):
    (buggy_calc / "big.py").write_text("\n".join(f"x = {i}" for i in range(1000)))

    out = read_file(Workspace(buggy_calc), "big.py")

    assert out.endswith("[truncated]")
    assert len(out.splitlines()) == 401  # 400 lines plus the marker


@pytest.mark.parametrize("start, end", [(None, None), (2, 3), (3, 100)])
def test_read_file_says_when_it_reaches_the_end_of_the_file(buggy_calc: Path, start, end):
    # Seen in the Base traces: with no end signal, the model re-read the last line ~25 times.
    (buggy_calc / "short.py").write_text("a = 1\nb = 2\nc = 3\n")

    out = read_file(Workspace(buggy_calc), "short.py", start=start, end=end)

    assert out.splitlines()[-2:] == ["   3  c = 3", "[end of file: 3 lines]"]


def test_read_file_says_nothing_about_the_end_before_the_last_line(buggy_calc: Path):
    (buggy_calc / "short.py").write_text("a = 1\nb = 2\nc = 3\n")

    out = read_file(Workspace(buggy_calc), "short.py", start=1, end=2)

    assert out.splitlines() == ["   1  a = 1", "   2  b = 2"]


def test_read_file_cut_by_the_byte_limit_does_not_claim_the_end(buggy_calc: Path):
    (buggy_calc / "wide.py").write_text("\n".join("x" * 100_000 for _ in range(3)))

    out = read_file(Workspace(buggy_calc), "wide.py")

    assert out.endswith("[truncated]") and "end of file" not in out


# --- search_code ---------------------------------------------------------------------------


def test_search_code_returns_path_and_line(buggy_calc: Path):
    hits = search_code(Workspace(buggy_calc), r"def median")

    assert hits == [
        {"path": "calc.py", "line": 11, "text": "def median(values: list[float]) -> float:"}
    ]


def test_search_code_no_match_is_an_empty_list(buggy_calc: Path):
    assert search_code(Workspace(buggy_calc), r"def does_not_exist") == []


def test_search_code_invalid_regex_is_an_error(buggy_calc: Path):
    with pytest.raises(ToolError, match="invalid regular expression"):
        search_code(Workspace(buggy_calc), r"def (")


def test_search_code_cuts_a_long_line(buggy_calc: Path):
    (buggy_calc / "table.py").write_text("table = [" + "1, " * 100_000 + "]\n")

    (hit,) = search_code(Workspace(buggy_calc), r"^table")

    assert hit["text"].startswith("table = [1, 1, ")
    assert hit["text"].endswith(" [truncated]")
    assert len(hit["text"]) == MAX_SEARCH_LINE_CHARS + len(" [truncated]")


def test_search_code_output_stays_small_when_every_hit_is_a_long_line(buggy_calc: Path):
    (buggy_calc / "table.py").write_text(("row = '" + "x" * 50_000 + "'\n") * 60)

    result = execute(
        "search_code", json.dumps({"pattern": "^row"}), Workspace(buggy_calc), CODER_TOOLS
    )

    assert len(json.loads(result.output)) == MAX_SEARCH_HITS + 1  # the last entry is the note
    assert len(result.output) < 25_000


@pytest.mark.parametrize("before, after", [(1_000, 1_000), (1_000, 0), (160, 1_000)])
def test_search_code_cut_keeps_the_match(buggy_calc: Path, before: int, after: int):
    # 280 characters: the match fits the limit only if the cut is centered on it.
    match = "needle" + "n" * 268 + "needle"
    line = "    " + "a" * before + match + "b" * after
    (buggy_calc / "table.py").write_text(line + "\n")

    (hit,) = search_code(Workspace(buggy_calc), "needlen+needle")

    assert match in hit["text"]
    assert hit["text"].startswith("[truncated] ")
    assert hit["text"].endswith(" [truncated]") == (after > 0)
    shown = hit["text"].removeprefix("[truncated] ").removesuffix(" [truncated]")
    assert len(shown) == MAX_SEARCH_LINE_CHARS


def test_search_code_cut_shows_the_start_of_a_match_over_the_limit(buggy_calc: Path):
    (buggy_calc / "table.py").write_text("a" * 1_000 + "needle" + "n" * 1_000 + "\n")

    (hit,) = search_code(Workspace(buggy_calc), "needlen+")

    assert hit["text"].startswith("[truncated] needlen")


@pytest.mark.parametrize("extra", [0, 1])
def test_search_code_says_when_matches_are_left_out(buggy_calc: Path, extra: int):
    (buggy_calc / "many.py").write_text("needle\n" * (MAX_SEARCH_HITS + extra))

    hits = search_code(Workspace(buggy_calc), "needle")

    assert [h["line"] for h in hits[:MAX_SEARCH_HITS]] == list(range(1, MAX_SEARCH_HITS + 1))
    notes = hits[MAX_SEARCH_HITS:]
    assert len(notes) == extra
    for note in notes:
        assert f"only the first {MAX_SEARCH_HITS} matches" in note["note"]


@pytest.mark.parametrize("count", [1, MAX_SEARCH_HITS])
def test_search_code_skips_a_symlink_to_a_missing_file(buggy_calc: Path, count: int):
    (buggy_calc / "many.py").write_text("needle\n" * count)
    (buggy_calc / "zz_link.py").symlink_to("missing.py")

    hits = search_code(Workspace(buggy_calc), "needle")

    assert len(hits) == count


@pytest.mark.parametrize("name", ["loop.py", "loop.txt"])  # matches the glob, does not match
def test_search_code_skips_a_symlink_loop(buggy_calc: Path, name: str):
    (buggy_calc / "one.py").write_text("needle\n")
    (buggy_calc / name).symlink_to(name)

    hits = search_code(Workspace(buggy_calc), "needle")

    assert [hit["path"] for hit in hits] == ["one.py"]


@pytest.mark.parametrize("path", ["pkg/one.py", "pkg", "pkg/"])
def test_search_code_path_limits_the_search(buggy_calc: Path, path: str):
    (buggy_calc / "pkg").mkdir()
    (buggy_calc / "pkg" / "one.py").write_text("needle = 1\n")
    (buggy_calc / "other.py").write_text("needle = 2\n")
    args = json.dumps({"pattern": "needle", "path": path})

    result = execute("search_code", args, Workspace(buggy_calc), CODER_TOOLS)

    assert json.loads(result.output) == [{"path": "pkg/one.py", "line": 1, "text": "needle = 1"}]


def test_search_code_path_to_a_file_does_not_need_to_match_the_glob(buggy_calc: Path):
    (buggy_calc / "data.json").write_text('{"needle": 1}\n')

    hits = search_code(Workspace(buggy_calc), "needle", path="data.json")

    assert [hit["path"] for hit in hits] == ["data.json"]


def test_search_code_glob_still_applies_in_a_folder(buggy_calc: Path):
    (buggy_calc / "pkg").mkdir()
    (buggy_calc / "pkg" / "one.py").write_text("needle = 1\n")
    (buggy_calc / "pkg" / "two.txt").write_text("needle\n")

    hits = search_code(Workspace(buggy_calc), "needle", glob="*.txt", path="pkg")

    assert [hit["path"] for hit in hits] == ["pkg/two.txt"]


@pytest.mark.parametrize(
    "glob, found",
    [
        ("pkg/*.txt", ["pkg/two.txt"]),
        ("pkg/*", ["pkg/conftest.py", "pkg/two.txt"]),
        ("**/conftest.py", ["conftest.py", "pkg/conftest.py"]),
        ("conftest.py", ["conftest.py", "pkg/conftest.py"]),  # no "/": the name only
        ("docs/*.rst", []),
    ],
)
def test_search_code_glob_with_a_slash_matches_the_path(buggy_calc: Path, glob: str, found):
    # A glob with "/" used to match no file name, and the model read [] as "no such code".
    (buggy_calc / "conftest.py").write_text("needle = 0\n")
    (buggy_calc / "pkg").mkdir()
    (buggy_calc / "pkg" / "conftest.py").write_text("needle = 1\n")
    (buggy_calc / "pkg" / "two.txt").write_text("needle\n")

    hits = search_code(Workspace(buggy_calc), "needle", glob=glob)

    assert [hit["path"] for hit in hits] == found


def test_search_code_missing_path_is_an_error(buggy_calc: Path):
    with pytest.raises(ToolError, match="path not found"):
        search_code(Workspace(buggy_calc), "x", path="nope")


@pytest.mark.parametrize("path", ["../outside.txt", "/etc/passwd", "link.txt"])
def test_search_code_blocks_paths_outside_the_workspace(buggy_calc: Path, path: str):
    (buggy_calc.parent / "outside.txt").write_text("secret")
    (buggy_calc / "link.txt").symlink_to(buggy_calc.parent / "outside.txt")

    with pytest.raises(ToolError):
        search_code(Workspace(buggy_calc), "secret", path=path)


# --- edit_file -----------------------------------------------------------------------------


def test_edit_file_replaces_a_unique_match(buggy_calc: Path):
    edit_file(Workspace(buggy_calc), "calc.py", BUGGY_LINE, FIXED_LINES)

    assert FIXED_LINES in (buggy_calc / "calc.py").read_text()


def test_edit_file_old_text_not_found_is_an_error(buggy_calc: Path):
    with pytest.raises(ToolError, match="not found"):
        edit_file(Workspace(buggy_calc), "calc.py", "no such text", "x")


def test_edit_file_shows_the_exact_text_when_only_whitespace_differs(buggy_calc: Path):
    calc = buggy_calc / "calc.py"
    before = calc.read_text()
    # As copied from read_file output: two extra spaces of indentation on the second line.
    old = "ordered = sorted(values)\n      return ordered[len(ordered) // 2]"

    with pytest.raises(ToolError) as error:
        edit_file(Workspace(buggy_calc), "calc.py", old, "x")

    message = str(error.value)
    assert "lines 15-16 match it except for whitespace" in message
    assert (
        "<<<\n    ordered = sorted(values)\n    return ordered[len(ordered) // 2]\n>>>" in message
    )
    assert calc.read_text() == before  # the edit stays exact: nothing is written


def test_edit_file_ambiguous_match_is_an_error(buggy_calc: Path):
    with pytest.raises(ToolError, match="found 3 times"):
        edit_file(Workspace(buggy_calc), "calc.py", "if not values:", "if values == []:")


def test_edit_file_blocks_paths_outside_the_workspace(buggy_calc: Path):
    with pytest.raises(ToolError, match="outside"):
        edit_file(Workspace(buggy_calc), "../calc.py", "a", "b")


@pytest.mark.parametrize(
    "path",
    [
        "tests/test_calc.py",
        ".github/workflows/ci.yml",
        ".git/config",
        "conftest.py",
        # pytest config: an edit here could skip or deselect the failing tests
        "pytest.ini",
        ".pytest.ini",
        "pytest.toml",
        ".pytest.toml",
        "pyproject.toml",
        "setup.cfg",
        "tox.ini",
    ],
)
def test_edit_file_protects_tests_test_config_and_ci(buggy_calc: Path, path: str):
    target = buggy_calc / path
    target.parent.mkdir(parents=True, exist_ok=True)
    target.touch()

    with pytest.raises(ToolError, match="not allowed"):
        edit_file(Workspace(buggy_calc), path, "a", "b")


@pytest.mark.parametrize(
    ("path", "base_may_edit", "strict_may_edit"),
    [
        ("pkg/code.py", True, True),  # the repo's code: always editable
        ("tests/helpers.py", False, False),  # tests/ folders: protected by both guards
        ("pkg/test_x.py", False, False),  # test_*.py files: protected by both
        ("test/core/helpers.py", True, False),  # test/ folders: only the strict guard
        ("pkg/core_test.py", True, False),  # *_test.py files: only the strict guard
    ],
)
def test_the_strict_guard_also_protects_test_folders_and_test_suffix_files(
    tmp_path: Path, path: str, base_may_edit: bool, strict_may_edit: bool
):
    (tmp_path / path).parent.mkdir(parents=True, exist_ok=True)

    assert may_edit(Workspace(tmp_path), path) == base_may_edit
    assert may_edit(Workspace(tmp_path, protect_all_tests=True), path) == strict_may_edit


def may_edit(workspace: Workspace, path: str) -> bool:
    """True if edit_file changes the file; False if its guard refuses the path."""
    (workspace.root / path).write_text("x = 1\n")
    try:
        edit_file(workspace, path, "x = 1", "x = 2")
    except ToolError as error:
        assert "not allowed" in str(error)
        return False
    return True


# --- write_repro_test ----------------------------------------------------------------------

TEST_BODY = "def test_bug():\n    assert False\n"


@pytest.fixture
def repo(tmp_path: Path) -> Workspace:
    """A repo with tests in three layouts: tests/, test/ with *_test.py, and inside a package."""
    for path in ("tests/test_a.py", "test/core/b_test.py", "pkg/tests/test_c.py", "pkg/mod.py"):
        (tmp_path / path).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / path).write_text("x = 1\n")
    return Workspace(tmp_path)


@pytest.mark.parametrize("folder", ["tests", "test/core", "pkg/tests"])
def test_the_tester_writes_its_file_next_to_the_repos_tests(repo: Workspace, folder: str):
    path = f"{folder}/{REPRO_TEST_FILE}"

    out = write_repro_test(repo, path, TEST_BODY)

    assert out == f"wrote {path} (2 lines)"
    assert (repo.root / path).read_text() == TEST_BODY


def test_a_second_write_overwrites_the_same_file(repo: Workspace):
    path = f"tests/{REPRO_TEST_FILE}"
    write_repro_test(repo, path, "old\n")

    write_repro_test(repo, path, TEST_BODY)

    assert (repo.root / path).read_text() == TEST_BODY


@pytest.mark.parametrize(
    ("path", "error"),
    [
        ("tests/test_other.py", "must be named"),  # any other name
        ("tests/test_a.py", "must be named"),  # one of the repo's own tests
        (f"new/{REPRO_TEST_FILE}", "holds no test files"),  # a new folder
        (f"pkg/{REPRO_TEST_FILE}", "holds no test files"),  # a folder with code, no tests
        (f"tests/../tests/{REPRO_TEST_FILE}", "must not contain '..'"),
        (f"/tmp/{REPRO_TEST_FILE}", "relative to the repository root"),
    ],
)
def test_write_repro_test_refuses_every_other_path(repo: Workspace, path: str, error: str):
    with pytest.raises(ToolError, match=error):
        write_repro_test(repo, path, TEST_BODY)


def test_write_repro_test_refuses_a_symlink_that_leads_outside(repo: Workspace, tmp_path: Path):
    outside = tmp_path.parent / "outside_tests"
    outside.mkdir()
    (outside / "test_x.py").write_text("x = 1\n")
    (repo.root / "linked").symlink_to(outside)

    with pytest.raises(ToolError, match="outside the repository"):
        write_repro_test(repo, f"linked/{REPRO_TEST_FILE}", TEST_BODY)


def test_the_tester_writes_one_test_file_not_two(repo: Workspace):
    write_repro_test(repo, f"tests/{REPRO_TEST_FILE}", TEST_BODY)

    with pytest.raises(ToolError, match=f"already wrote tests/{REPRO_TEST_FILE}"):
        write_repro_test(repo, f"pkg/tests/{REPRO_TEST_FILE}", TEST_BODY)


def test_write_repro_test_refuses_a_file_that_is_too_large(repo: Workspace):
    with pytest.raises(ToolError, match="larger than"):
        write_repro_test(repo, f"tests/{REPRO_TEST_FILE}", "x" * (MAX_READ_BYTES + 1))


def test_only_the_tester_may_write_the_test_and_the_coder_cannot_edit_it(repo: Workspace):
    path = f"tests/{REPRO_TEST_FILE}"
    write_repro_test(repo, path, TEST_BODY)
    raw_args = json.dumps({"path": path, "content": TEST_BODY})

    assert "write_repro_test" in TESTER_TOOLS and "edit_file" not in TESTER_TOOLS
    assert not execute("write_repro_test", raw_args, repo, CODER_TOOLS).ok
    with pytest.raises(ToolError, match="not allowed"):
        edit_file(repo, path, "assert False", "assert True")


# --- run_tests -----------------------------------------------------------------------------

FAILING_RUN = """\
....F.
=========================== short test summary info ============================
FAILED tests/test_calc.py::test_median_even_length - assert 3 == 2.5
1 failed, 5 passed in 0.03s
"""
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


# --- registry ------------------------------------------------------------------------------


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
