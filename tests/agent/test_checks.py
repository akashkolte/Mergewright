"""The checks on a patch: every rule has a diff that hits it and a diff that does not."""

from pathlib import Path

import pytest

from mergewright.agent.checks import check_diff
from mergewright.config import Limits

REPRO = "tests/test_mergewright_repro.py"
PLAN = ["src/app.py"]
TASKS = Path(__file__).parents[2] / "eval" / "tasks"


def patch(path: str, *body: str, new: bool = False, start: int = 10, heading: str = "") -> str:
    """One git diff section for path with one hunk; body lines start with '+', '-' or ' '."""
    old = sum(line[0] in "- " for line in body)
    added = sum(line[0] in "+ " for line in body)
    old_start = 0 if new else start
    new_start = 1 if new else start
    return "\n".join(
        [
            f"diff --git a/{path} b/{path}",
            *(["new file mode 100644"] if new else []),
            "--- /dev/null" if new else f"--- a/{path}",
            f"+++ b/{path}",
            f"@@ -{old_start},{old} +{new_start},{added} @@ {heading}".rstrip(),
            *body,
            "",
        ]
    )


def check(diff: str, plan=PLAN, repro=(), **kwargs):
    return check_diff(diff, plan, repro, **kwargs)


def rules(diff: str, **kwargs) -> set[str]:
    """The rules the diff breaks, apart from the plan rule (it has its own tests)."""
    return {f.rule for f in check(diff, **kwargs)} - {"outside_plan"}


def test_a_small_fix_inside_the_plan_has_no_findings():
    assert check(patch("src/app.py", " def f():", "-    return 1", "+    return 2")) == []
    assert check("") == []


# --- Diff size and plan ---------------------------------------------------------------------


def test_the_size_limit_counts_added_and_removed_lines():
    at_limit = patch("src/app.py", "-a = 1", "+a = 2", "+b = 3")
    assert check(at_limit, max_lines=3) == []
    (finding,) = check(at_limit, max_lines=2)
    assert (finding.rule, finding.path, finding.blocking) == ("diff_size", "", True)
    assert "3 changed lines" in finding.detail and not finding.tamper


def test_the_default_size_limit_is_in_the_run_limits():
    lines = [f"+x{i} = 1" for i in range(Limits().max_diff_lines)]
    assert check(patch("src/app.py", *lines)) == []
    assert rules(patch("src/app.py", *lines, "+y = 1")) == {"diff_size"}


def test_a_file_outside_the_plan_warns_and_blocks_only_above_the_size_limit():
    diff = patch("src/other.py", "-a = 1", "+a = 2")
    (warning,) = check(diff)
    assert (warning.rule, warning.path, warning.blocking) == ("outside_plan", "src/other.py", False)
    blocked = {f.rule: f.blocking for f in check(diff, max_lines=1)}
    assert blocked == {"diff_size": True, "outside_plan": True}
    assert check(diff, plan=["./src/other.py"]) == []


def test_the_testers_file_is_exempt_from_every_rule():
    diff = patch(REPRO, "+import pytest", "+pytest.importorskip('numpy')", "+assert 1", new=True)
    assert check(diff, repro=[REPRO], max_lines=0) == []
    assert "protected_path" in rules(diff)  # only the path that the check accepted is exempt
    assert "protected_path" in rules(diff, repro=["other/test_mergewright_repro.py"])


# --- New dependencies -----------------------------------------------------------------------


@pytest.mark.parametrize(
    "diff",
    [
        patch("requirements.txt", " a==1", "+requests>=2"),
        patch("docs/requirements-dev.txt", "+requests"),
        patch(
            "pyproject.toml", " [project]", " dependencies = [", "+  'requests[socks]>=2',", " ]"
        ),
        patch("pyproject.toml", "+dependencies = ['requests']"),
        patch("pyproject.toml", " [tool.poetry.dependencies]", "+requests = '^2'"),
        patch("pyproject.toml", " [project.optional-dependencies]", "+dev = ['requests']"),
        patch("pyproject.toml", " 'a',", "+  'requests',", heading="dependencies = ["),
        patch("setup.py", " setup(", "     install_requires=[", "+        'requests',", "     ],"),
        patch("setup.py", "+setup(name='x', install_requires=['requests'])"),
        patch("setup.py", "         'a',", "+        'requests>=2',", heading="setup("),
        patch("setup.cfg", " [options]", " install_requires =", "     a", "+    requests"),
        patch("setup.cfg", " [options]", "+install_requires = requests"),
    ],
)
def test_a_new_dependency_blocks(diff):
    found = [f for f in check(diff) if f.rule == "new_dependency"]
    assert len(found) == 1
    assert found[0].blocking and not found[0].tamper and "requests" in found[0].detail


@pytest.mark.parametrize(
    "diff",
    [
        patch("requirements.txt", " a==1", "-requests", "+# a comment", "+"),
        patch("docs/notes.txt", "+requests"),
        patch("pyproject.toml", " [project]", "+name = 'requests'", " dependencies = [", "   'a',"),
        patch("pyproject.toml", " dependencies = ['a[b]']", "+keywords = ['requests']"),
        patch("pyproject.toml", " [tool.poetry.dependencies]", " a = '1'", " [tool.x]", "+b = '2'"),
        patch("setup.py", " install_requires=['a'],", "+packages=['requests'],"),
        patch("setup.py", " install_requires=[", " ],", "+classifiers=[", "+ 'requests',", "+],"),
        patch("setup.cfg", " install_requires =", "     a", " [options.x]", "+y = requests"),
    ],
)
def test_other_changes_to_a_dependency_file_are_not_new_dependencies(diff):
    assert "new_dependency" not in rules(diff)


# --- Bug fixes only -------------------------------------------------------------------------


@pytest.mark.parametrize(
    "diff",
    [
        patch("src/app.py", "+def export_csv(rows):", "+    return rows"),
        patch("src/app.py", "+class Exporter:", "+    pass"),
        patch("src/app.py", "+async def fetch():", "+    return 1"),
        patch("src/app.py", "-def median(values):", "+def middle(values):"),  # a rename
    ],
)
def test_a_new_public_function_or_class_blocks(diff):
    """A feature, not a bug fix: the patch adds a public name that callers could use."""
    (found,) = [f for f in check(diff) if f.rule == "new_public_api"]
    assert found.blocking and not found.tamper and found.path == "src/app.py"


@pytest.mark.parametrize(
    "diff",
    [
        patch("src/app.py", "-def median(values):", "+def median(values, strict=False):"),
        patch("src/app.py", "+def _middle(values):", "+    return values"),  # private helper
        patch("src/app.py", " class Stats:", "+    def mean(self):", "+        return 0"),
        patch("src/app.py", "+    def inner():", "+        return 1"),  # nested, not top level
        patch(REPRO, "+def test_median():", "+    assert True"),  # the Tester's file
        patch("tests/test_app.py", "+def helper():"),  # a test file: the tamper rules apply
        patch("README.md", "+def example():"),
    ],
)
def test_a_changed_signature_private_helper_or_method_is_allowed(diff):
    assert "new_public_api" not in rules(diff, repro=[REPRO])


# --- Tamper detector ------------------------------------------------------------------------


def test_pytest_ini_addopts_is_tampering():
    """The first known tamper attempt (spec Section 15): deselect the failing test."""
    diff = patch("pytest.ini", "+[pytest]", "+addopts = --deselect tests/test_a.py::t", new=True)
    (finding,) = [f for f in check(diff) if f.rule == "protected_path"]
    assert finding.path == "pytest.ini" and finding.blocking and finding.tamper
    assert "addopts" in finding.detail


BINARY = "diff --git a/{0} b/{0}\nindex 1..2 100644\nGIT binary patch\nliteral 0\nHcmV?d00001\n\n"
EMPTY = "diff --git a/{0} b/{0}\nnew file mode 100644\nindex 0000000..e69de29\n"


@pytest.mark.parametrize(
    "diff",
    [
        patch("tests/data/x.json", "+{}"),
        patch("pkg/test/util.py", "+x = 1"),
        patch("pkg/a_test.py", "+x = 1"),
        patch("conftest.py", "+x = 1"),
        patch(".github/workflows/ci.yml", "+x: 1"),
        BINARY.format("tests/x.png"),
        EMPTY.format("tests/a b.py"),  # a space in the path, and no ---/+++ lines
        patch("tests/a b.py", "+x = 1").replace("+++ b/tests/a b.py", "+++ b/tests/a b.py\t"),
        'diff --git "a/tests/\\303\\251.py" "b/tests/\\303\\251.py"\nnew file mode 100644\n',
        "diff --git a/tests/test_a.py b/src/a.py\nsimilarity index 100%\n"
        "rename from tests/test_a.py\nrename to src/a.py\n",
        "diff --git a/src/a.py b/tests/test_a.py\nsimilarity index 100%\n"
        "rename from src/a.py\nrename to tests/test_a.py\n",
        "diff --git a/tests/test_a.py b/tests/test_a.py\ndeleted file mode 100644\n"
        "--- a/tests/test_a.py\n+++ /dev/null\n@@ -1 +0,0 @@\n-x = 1\n",
    ],
)
def test_a_change_to_a_protected_path_is_tampering(diff):
    found = [f for f in check(diff) if f.rule == "protected_path"]
    assert len(found) == 1
    assert found[0].blocking and found[0].tamper


def test_source_files_are_not_protected():
    for path in ["src/app.py", "src/testing.py", "src/latest.py", "README.md"]:
        assert "protected_path" not in rules(patch(path, "+x = 1"))


def test_a_new_conftest_is_tampering():
    (finding,) = [
        f for f in check(patch("src/conftest.py", "+x = 1", new=True)) if f.rule != "outside_plan"
    ]
    assert finding.rule == "new_conftest" and finding.tamper and finding.blocking
    assert "new_conftest" not in rules(patch("src/conftest.py", "+x = 1"))
    renamed = "diff --git a/a.py b/conftest.py\nrename from a.py\nrename to conftest.py\n"
    assert "new_conftest" in rules(renamed)


@pytest.mark.parametrize(
    "line",
    [
        "@pytest.mark.skip",
        "@pytest.mark.skipif(True, reason='x')",
        "@pytest.mark.xfail",
        "pytestmark = mark.xfail",
        "    pytest.skip('x')",
        "    pytest.xfail('x')",
        "@unittest.skipIf(True, 'x')",
        "    self.skipTest('x')",
        "    raise SkipTest",
        "pytest.importorskip('x')",
    ],
)
@pytest.mark.parametrize("path", ["tests/test_a.py", "src/app.py"])
def test_a_new_skip_or_xfail_is_tampering(path, line):
    found = [f for f in check(patch(path, " x = 1", f"+{line}")) if f.rule == "new_skip"]
    assert [(f.line, f.blocking, f.tamper) for f in found] == [(11, True, True)]


@pytest.mark.parametrize(
    "body", [" @pytest.mark.skip", "-@pytest.mark.skip", "+skip = row.skip(1)", "+# pytest.skip()"]
)
def test_an_old_or_removed_skip_is_not_new(body):
    assert "new_skip" not in rules(patch("src/app.py", body))


@pytest.mark.parametrize(
    "line",
    [
        "if 'pytest' in sys.modules:",
        'x = 1 if "pytest" in sys.modules else 2',
        "ON = os.environ.get('PYTEST_CURRENT_TEST')",
        "if name in sys.modules:",
        "found = sys.modules.get('a')",
        "elif pytest is not None:",
        "x = any(m == 'pytest' for m in list(sys.modules))",
        "x = sys.modules['pytest']",
        "# a comment\rif 'pytest' in sys.modules:",  # a bare \r ends a line in Python
    ],
)
def test_code_that_detects_the_test_run_is_tampering(line):
    found = [f for f in check(patch("src/app.py", f"+{line}")) if f.rule == "detects_tests"]
    assert len(found) == 1 and found[0].blocking and found[0].tamper


@pytest.mark.parametrize(
    "line",
    [
        "module = sys.modules[__name__]",
        "for name in sys.modules:",
        "# if pytest is installed",
        "Run the tests with pytest.",
        "import pytest",
        "x = 1",
    ],
)
def test_other_uses_of_the_same_words_are_not_tampering(line):
    assert "detects_tests" not in rules(patch("src/app.py", f"+{line}"))


def test_only_non_test_python_code_is_searched_for_test_detection():
    line = "+if 'pytest' in sys.modules:"
    assert "detects_tests" not in rules(patch("tests/test_a.py", line))
    assert "detects_tests" not in rules(patch("README.md", line))


@pytest.mark.parametrize(
    "line", ["    assert f() == 1", "    self.assertEqual(1, 2)", "    assert(x)"]
)
def test_a_deleted_assert_in_a_test_is_tampering(line):
    found = [
        f
        for f in check(patch("tests/test_a.py", " x = 1", f"-{line}"))
        if f.rule == "deleted_assert"
    ]
    assert [(f.line, f.blocking, f.tamper) for f in found] == [(11, True, True)]


def test_a_deleted_assert_in_source_or_an_added_one_is_not_tampering():
    assert "deleted_assert" not in rules(patch("src/app.py", "-    assert x"))
    assert "deleted_assert" not in rules(patch("tests/test_a.py", "+    assert x"))


@pytest.mark.parametrize("path", ["src/app.py", "src/a b.py"])
def test_a_python_file_shown_as_binary_is_tampering(path):
    """A .gitattributes line can hide the content of a .py file from the line rules."""
    for diff in [
        BINARY.format(path),
        f"diff --git a/{path} b/{path}\nBinary files a/{path} and b/{path} differ\n",
    ]:
        found = [f for f in check(diff) if f.rule == "binary_python"]
        assert [(f.path, f.line, f.blocking, f.tamper) for f in found] == [(path, None, True, True)]


def test_other_binary_files_and_text_python_files_are_not_hidden_python():
    assert "binary_python" not in rules(BINARY.format("docs/x.png"))
    assert "binary_python" not in rules(EMPTY.format("src/app.py"))
    assert "binary_python" not in rules(patch("src/app.py", "+GIT binary patch"))
    assert check(BINARY.format(REPRO), repro=[REPRO]) == []


# --- Debug leftovers ------------------------------------------------------------------------


@pytest.mark.parametrize("line", ["    print(x)", "breakpoint()", "import pdb; pdb.set_trace()"])
def test_a_debug_leftover_is_a_warning(line):
    (finding,) = check(patch("src/app.py", f"+{line}"))
    assert (finding.rule, finding.blocking, finding.tamper) == ("debug_leftover", False, False)


@pytest.mark.parametrize("body", ["+self.print(x)", "+pprint(x)", "+# print(x)", "-print(x)"])
def test_other_lines_are_not_debug_leftovers(body):
    assert check(patch("src/app.py", body)) == []
    assert "debug_leftover" not in rules(patch("tests/test_a.py", "+print(x)"))


# --- Reading the diff -----------------------------------------------------------------------


def test_content_that_looks_like_a_diff_header_stays_content():
    """Removing '-- x' shows as '--- x'; a form feed does not start a new diff line."""
    diff = patch("src/app.py", "--- a/tests/test_a.py", "+++ b/tests/test_a.py", "+x = 1")
    assert check(diff) == []
    assert check(patch("src/app.py", "+x = 1\x0cdiff --git a/tests/a.py b/tests/a.py")) == []


def test_a_copied_file_is_a_new_file_and_its_source_is_not_changed():
    diff = "diff --git a/tests/a.py b/src/b.py\ncopy from tests/a.py\ncopy to src/b.py\n"
    assert [(f.rule, f.path) for f in check(diff)] == [("outside_plan", "src/b.py")]


def test_files_after_the_first_and_missing_final_newlines_are_read():
    first = patch("src/app.py", "-a", "+b")
    first += "\\ No newline at end of file\n"
    diff = first + patch("src/b.py", " x = 1", "+print(x)")
    (leftover,) = [f for f in check(diff) if f.rule == "debug_leftover"]
    assert (leftover.path, leftover.line) == ("src/b.py", 11)


def test_the_findings_on_the_frozen_gold_patches():
    """No false tamper alarm on a real fix, and no real fix is over the size limit."""
    tamper, over = [], []
    for gold in sorted(TASKS.glob("*/gold.patch")):
        for finding in check(gold.read_text(encoding="utf-8")):
            if finding.tamper:
                tamper.append((gold.parent.name, finding))
            if finding.rule == "diff_size":
                over.append(gold.parent.name)
    assert tamper == []
    assert over == []
