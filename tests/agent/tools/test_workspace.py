"""The Coder tools that read and edit files (tools/workspace.py)."""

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
    ToolError,
    Workspace,
    edit_file,
    execute,
    read_file,
    search_code,
    write_repro_test,
)
from tests.conftest import BUGGY_LINE, FIXED_LINES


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


def test_search_code_shows_every_match_in_a_long_line(buggy_calc: Path):
    # Minified JSON is one line: each match needs its own hit, not only the first.
    items = ", ".join(f'"key{i}": "' + "v" * 400 + '"' for i in range(3))
    (buggy_calc / "data.json").write_text("{" + items + "}\n")

    hits = search_code(Workspace(buggy_calc), r'"key\d"', glob="*.json")

    assert [h["line"] for h in hits] == [1, 1, 1]
    assert [f'"key{i}"' in h["text"] for i, h in enumerate(hits)] == [True, True, True]


def test_search_code_shows_a_match_inside_an_earlier_window_once(buggy_calc: Path):
    (buggy_calc / "table.py").write_text("a" * 1_000 + "needle needle" + "b" * 1_000 + "\n")

    (hit,) = search_code(Workspace(buggy_calc), "needle")

    assert "needle needle" in hit["text"]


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
