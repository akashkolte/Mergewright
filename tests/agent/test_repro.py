"""The reproduction check (repro.py).

Most tests run real pytest on a tiny git repo through LocalSandbox: no Docker and no model. The
rest use ScriptedSandbox for cases that real pytest cannot show on demand (flaky, timeout).
"""

import subprocess
from pathlib import Path

import pytest

from mergewright.agent.repro import check_reproduction, crash_lines, judge_run, repro_section
from mergewright.agent.tools import REPRO_TEST_FILE
from mergewright.sandbox import ExecResult
from tests.fakes import LocalSandbox, ScriptedSandbox

REPRO_PATH = f"tests/{REPRO_TEST_FILE}"
COMMAND = "python -m pytest -q -p no:cacheprovider"

# The repo's code. add() has the bug: it ignores b.
CODE = """\
def add(a, b):
    return a


def first(items):
    return items.head


def total(items):
    return undefined_helper(items)
"""


def git(root: Path, *args: str) -> str:
    proc = subprocess.run(
        ["git", "-c", "user.email=t@t", "-c", "user.name=t", *args],
        cwd=root, check=True, capture_output=True, text=True,
    )  # fmt: skip
    return proc.stdout.strip()


@pytest.fixture
def repo(tmp_path: Path) -> tuple[LocalSandbox, str]:
    """A git repo with the buggy code and one existing test. Returns the sandbox and base SHA."""
    (tmp_path / "pkg").mkdir()
    (tmp_path / "pkg" / "__init__.py").write_text(CODE)
    (tmp_path / "tests").mkdir()
    (tmp_path / "tests" / "test_old.py").write_text("def test_old():\n    pass\n")
    git(tmp_path, "init", "-q")
    git(tmp_path, "add", "-A")
    git(tmp_path, "commit", "-q", "-m", "base")
    return LocalSandbox(tmp_path), git(tmp_path, "rev-parse", "HEAD")


def check(repo: tuple[LocalSandbox, str], test_code: str):
    """Write the Tester's file, turn it into a patch, and run the check on it."""
    sandbox, base = repo
    sandbox.reset(base, "")
    (sandbox.root / REPRO_PATH).write_text(test_code)
    patch = sandbox.diff()
    return check_reproduction(sandbox, base, patch, COMMAND, REPRO_PATH, timeout_s=60, runs=3)


# --- What counts as showing the bug --------------------------------------------------------


@pytest.mark.parametrize(
    ("test_code", "reason"),
    [
        # Valid: the failure comes from the bug.
        ("from pkg import add\ndef test_x():\n    assert add(1, 2) == 3\n", "ok"),
        ("from pkg import first\ndef test_x():\n    first([1])\n", "ok"),  # repo raises it
        ("from pkg import total\ndef test_x():\n    total([1])\n", "ok"),  # NameError in repo
        # Not valid: the test itself is broken.
        ("def test_x():\n    undefined_in_test()\n", "broken_test"),  # NameError in test
        ("def test_x():\n    'text'.nope()\n", "broken_test"),  # AttributeError in test
        ("def test_x():\n    import not_a_module\n", "import_or_syntax"),
        ("import not_a_module\ndef test_x():\n    pass\n", "error_not_failure"),  # collection
        # Not valid: the test does not fail, or fails in setup.
        ("from pkg import add\ndef test_x():\n    assert add(1, 0) == 1\n", "passes_on_base"),
        (
            "import pytest\n@pytest.fixture\ndef f():\n    raise RuntimeError\n"
            "def test_x(f):\n    pass\n",
            "error_not_failure",
        ),
        ("x = 1\n", "no_tests"),
    ],
)
def test_the_check_accepts_only_failures_caused_by_the_bug(repo, test_code: str, reason: str):
    result = check(repo, test_code)

    assert (result.valid, result.reason) == (reason == "ok", reason)


def test_every_test_in_the_file_must_show_the_bug(repo):
    good = "def test_good():\n    assert add(1, 2) == 3\n"
    passing = "def test_passing():\n    assert add(1, 0) == 1\n"

    result = check(repo, f"from pkg import add\n{good}{passing}")

    assert result.reason == "passes_on_base"  # one passing test spoils the file


def test_a_valid_test_runs_three_times_after_one_reset(repo):
    sandbox, _ = repo
    sandbox.commands.clear()

    result = check(repo, "from pkg import add\ndef test_x():\n    assert add(1, 2) == 3\n")

    assert result.valid and len(result.outcomes_per_run) == 3
    test_id = f"{REPRO_PATH}::test_x"
    assert all(outcomes == {test_id: "FAILED"} for outcomes in result.outcomes_per_run)
    pytest_runs = [cmd for cmd in sandbox.commands if cmd[0] == "bash"]
    assert len(pytest_runs) == 3
    assert pytest_runs[0][-1].endswith(f"--tb=line -rA {REPRO_PATH}")  # only the test file


# --- Cases that need scripted output -------------------------------------------------------

FAILS = ExecResult(
    1,
    "==== FAILURES ====\n"
    f"/work/{REPRO_PATH}:3: assert 1 == 3\n"
    "==== short test summary info ====\n"
    f"FAILED {REPRO_PATH}::test_x - assert 1 == 3\n",
    False,
)
PASSES = ExecResult(0, f"==== short test summary info ====\nPASSED {REPRO_PATH}::test_x\n", False)


def test_a_test_that_fails_then_passes_is_flaky():
    sandbox = ScriptedSandbox([FAILS, PASSES])

    result = check_reproduction(sandbox, "base", "patch", COMMAND, REPRO_PATH, timeout_s=60, runs=3)

    assert (result.valid, result.reason) == (False, "flaky")
    assert sandbox.resets == [("base", "patch")]  # one reset, then stop at the first bad run


def test_a_test_that_passes_in_the_first_run_is_not_called_flaky():
    sandbox = ScriptedSandbox([PASSES])

    result = check_reproduction(sandbox, "base", "patch", COMMAND, REPRO_PATH, timeout_s=60, runs=3)

    assert result.reason == "passes_on_base"


def test_a_timeout_is_not_a_reproduction():
    sandbox = ScriptedSandbox([ExecResult(124, "", True)])

    result = check_reproduction(sandbox, "base", "patch", COMMAND, REPRO_PATH, timeout_s=60, runs=3)

    assert (result.valid, result.reason) == (False, "timed_out")


def test_output_without_a_crash_line_per_failure_is_not_trusted():
    no_crash_lines = f"==== short test summary info ====\nFAILED {REPRO_PATH}::test_x\n"

    assert judge_run(no_crash_lines, REPRO_PATH) == "unclear_output"


def test_crash_lines_are_read_only_from_the_failures_section():
    output = (
        "==== FAILURES ====\n"
        "/work/pkg/mod.py:2: requests.exceptions.HTTPError: 500\n"
        "/work/tests/test_r.py:9: assert 1 == 3\n"
        "==== PASSES ====\n"
        "x.py:3: printed by a passing test, not a crash line\n"
    )

    failures = crash_lines(output)

    assert [(f.path, f.exception) for f in failures] == [
        ("/work/pkg/mod.py", "HTTPError"),  # a dotted name: the last part is the type
        ("/work/tests/test_r.py", ""),  # a failed assert has no exception type
    ]


def test_repro_section_keeps_only_the_test_files_part_of_a_diff():
    test_part = (
        f"diff --git a/{REPRO_PATH} b/{REPRO_PATH}\nnew file mode 100644\n"
        f"--- /dev/null\n+++ b/{REPRO_PATH}\n@@ -0,0 +1 @@\n+def test_x(): pass\n"
    )
    other = "diff --git a/out.txt b/out.txt\nnew file mode 100644\n--- /dev/null\n+++ b/out.txt\n"

    assert repro_section(other + test_part) == (REPRO_PATH, test_part)
    assert repro_section(other) == ("", "")
