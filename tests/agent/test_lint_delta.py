"""lint_delta: the repo's own lint and type tools, as new problems on changed lines (D9).

Most tests give canned tool output to ScriptedSandbox. One runs real ruff on a git repo.
"""

import subprocess
from pathlib import Path

import pytest

from mergewright.agent.checks import LINT_MARKER, Finding, changed_lines, lint_delta
from mergewright.environments import CONDA_ACTIVATE
from mergewright.sandbox import ExecResult, SandboxError
from tests.fakes import LocalSandbox, ScriptedSandbox

# Line 2 of a.py is replaced by two lines: lines 2 and 3 are changed.
PATCH = """\
diff --git a/a.py b/a.py
--- a/a.py
+++ b/a.py
@@ -1,3 +1,4 @@
 import os
-x = 1
+x = 2
+y = 3
 z = 4
"""
NEW_FILE = """\
diff --git a/new.py b/new.py
new file mode 100644
--- /dev/null
+++ b/new.py
@@ -0,0 +1 @@
+x = 1
"""
CONFIG = """\
diff --git a/ruff.toml b/ruff.toml
--- a/ruff.toml
+++ b/ruff.toml
@@ -1 +1 @@
-line-length = 80
+exclude = ["*.py"]
"""
RUFF = "section pyproject.toml [tool.ruff]\ntool ruff\n"


def out(text: str, code: int = 1, timed_out: bool = False, marker: bool = True) -> ExecResult:
    return ExecResult(code, (f"{LINT_MARKER}\n" if marker else "") + text, timed_out)


CLEAN = out("", code=0)


def lint(*results: ExecResult, patch: str = PATCH, **kwargs) -> list[Finding]:
    sandbox = ScriptedSandbox(list(results))
    findings = lint_delta(sandbox, "abc1234", patch, changed_lines(patch, []), **kwargs)
    assert sandbox.results == []  # every canned result was used
    return findings


def test_changed_lines_are_the_added_lines_without_the_testers_files():
    assert changed_lines(PATCH + NEW_FILE, []) == {"a.py": {2, 3}, "new.py": {1}}
    assert changed_lines(PATCH + NEW_FILE, ["new.py"]) == {"a.py": {2, 3}}
    deleted = "diff --git a/b.py b/b.py\ndeleted file mode 100644\n--- a/b.py\n+++ /dev/null\n"
    assert changed_lines(deleted + "@@ -1 +0,0 @@\n-x\n", []) == {}


# --- Which problems count -------------------------------------------------------------------


def test_a_new_problem_on_a_changed_line_blocks():
    (finding,) = lint(out(RUFF), CLEAN, out("a.py:3: [F841] `y` is unused\n"))
    assert finding == Finding("lint", "a.py", 3, True, "ruff F841: `y` is unused")
    assert not finding.tamper


def test_a_problem_on_an_unchanged_line_does_not_count():
    assert lint(out(RUFF), CLEAN, out("a.py:4: [F841] `z` is unused\n")) == []


def test_an_old_problem_on_an_edited_line_does_not_count():
    """The numbers in a message can change with the edit: the problem is the same."""
    old = out("a.py:2: [E501] Line too long (90 > 88)\n")
    assert lint(out(RUFF), old, out("a.py:2: [E501] Line too long (95 > 88)\n")) == []


def test_a_second_problem_of_an_old_kind_is_new():
    old = out("a.py:2: [E501] Line too long (90 > 88)\n")
    new = out("a.py:2: [E501] Line too long (95 > 88)\na.py:3: [E501] Line too long (99 > 88)\n")
    assert [f.line for f in lint(out(RUFF), old, new)] == [3]


def test_an_old_problem_on_another_line_does_not_hide_a_new_one():
    old = out("a.py:3: [E501] Line too long (90 > 88)\n")  # an unchanged line of the base file
    new = out("a.py:3: [E501] Line too long (90 > 88)\na.py:4: [E501] Line too long (90 > 88)\n")
    assert [f.line for f in lint(out(RUFF), old, new)] == [3]


def test_a_problem_of_a_renamed_file_is_compared_with_its_old_name():
    patch = PATCH.replace("diff --git a/a.py b/a.py\n", "diff --git a/a.py b/b.py\n"
        "rename from a.py\nrename to b.py\n").replace("+++ b/a.py", "+++ b/b.py")  # fmt: skip
    old, new = out("a.py:2: [E1] bad\n"), out("./b.py:2: [E1] bad\nb.py:3: [E2] bad\n")
    assert [(f.path, f.line) for f in lint(out(RUFF), old, new, patch=patch)] == [("b.py", 3)]


def test_a_new_file_is_not_run_at_base():
    (finding,) = lint(out(RUFF), out("new.py:1: [E1] bad\n"), patch=NEW_FILE)
    assert (finding.path, finding.line) == ("new.py", 1)


# --- The tools ------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("probe", "tool"),
    [
        ("section pyproject.toml [tool.ruff.lint]\ntool ruff\n", "ruff"),
        ("file .ruff.toml\ntool ruff\n", "ruff"),
        ("file .flake8\ntool flake8\n", "flake8"),
        ("section tox.ini [flake8]\ntool flake8\n", "flake8"),
        ("section setup.cfg [mypy]\ntool mypy\n", "mypy"),
        ("file mypy.ini\ntool mypy\n", "mypy"),
        ("section pyproject.toml [[tool.mypy.overrides]]\ntool mypy\n", "mypy"),
    ],
)
def test_each_tool_runs_when_the_repo_configures_it(probe, tool):
    sandbox = ScriptedSandbox([out(probe), CLEAN, CLEAN])
    assert lint_delta(sandbox, "abc1234", PATCH, changed_lines(PATCH, [])) == []
    assert [f"{tool} " in argv[-1] and "./a.py" in argv[-1] for argv in sandbox.commands[1:]] == [
        True,
        True,
    ]


def test_a_tool_the_repo_does_not_configure_does_not_run():
    probe = "file pyproject.toml\nsection pyproject.toml [tool.black]\ntool ruff\ntool mypy\n"
    assert lint(out(probe)) == []


def test_mypy_errors_count_and_its_notes_do_not():
    probe = out("file mypy.ini\ntool mypy\n")
    new = out("a.py:3:5: error: Bad type  [assignment]\na.py:3: note: see docs\n")
    assert [f.detail for f in lint(probe, CLEAN, new)] == ["mypy assignment: Bad type"]


def test_two_tools_are_reported_together():
    probe = out(RUFF + "file .flake8\ntool flake8\n")
    new = [out("a.py:2: [F1] one\n"), out("a.py:3: [W1] two\n")]
    findings = lint(probe, CLEAN, CLEAN, *new)
    assert [f.detail for f in findings] == ["ruff F1: one", "flake8 W1: two"]


# --- A tool that did not run is never a pass ------------------------------------------------


def unavailable(findings: list[Finding]) -> str:
    (finding,) = findings
    assert (finding.rule, finding.path, finding.line) == ("lint_unavailable", "", None)
    assert not finding.blocking and not finding.tamper
    return finding.detail


def test_a_configured_tool_that_is_not_installed_is_unavailable():
    assert "ruff: not installed" in unavailable(lint(out("file ruff.toml\ntool mypy\n")))


@pytest.mark.parametrize(
    "broken",
    [
        out("", code=2),  # a usage or config error
        out("Traceback (most recent call last):\n"),  # exit 1, but no problem was listed
        out("a.py:3: [E1] bad\n", code=137),  # killed
        out("", code=0, timed_out=True),  # whatever the exit code
        out("a.py:3: [E1] bad\n", marker=False),  # the start of the output was cut
    ],
)
@pytest.mark.parametrize("side", ["base", "patch"])
def test_a_tool_that_failed_is_unavailable(broken, side):
    runs = [broken] if side == "base" else [CLEAN, broken]
    assert "ruff: " in unavailable(lint(out(RUFF), *runs))


def test_a_probe_that_failed_makes_every_tool_unavailable():
    assert "could not" in unavailable(lint(out("", code=1, marker=False)))


# --- The workspace --------------------------------------------------------------------------


def test_the_tools_see_only_the_python_part_and_the_patch_is_put_back():
    """A patch cannot pass by loosening the lint config."""
    patch = CONFIG + PATCH
    sandbox = ScriptedSandbox([out(RUFF), CLEAN, CLEAN])
    lint_delta(sandbox, "abc1234", patch, changed_lines(patch, []))
    assert sandbox.resets == [("abc1234", ""), ("abc1234", PATCH), ("abc1234", patch)]


def test_the_patch_is_put_back_when_the_sandbox_fails():
    class Failing(ScriptedSandbox):
        def exec(self, argv, timeout_s):
            raise SandboxError("gone")

    sandbox = Failing([])
    with pytest.raises(SandboxError):
        lint_delta(sandbox, "abc1234", PATCH, changed_lines(PATCH, []))
    assert sandbox.resets[-1] == ("abc1234", PATCH)


def test_a_patch_without_python_files_runs_nothing():
    sandbox = ScriptedSandbox([])
    assert lint_delta(sandbox, "abc1234", CONFIG, changed_lines(CONFIG, [])) == []
    assert sandbox.resets == [] and sandbox.commands == []


def test_the_tools_run_in_the_conda_env_of_a_task_image():
    sandbox = ScriptedSandbox([out("")])
    test_command = f"{CONDA_ACTIVATE} && pytest"
    lint_delta(sandbox, "abc1234", PATCH, changed_lines(PATCH, []), test_command=test_command)
    assert sandbox.commands[0][-1].startswith(f"{CONDA_ACTIVATE} && ")


def test_a_patch_that_is_not_utf8_is_left_alone():
    """The sandbox replaced its bytes, so the patch cannot be applied again."""
    sandbox = ScriptedSandbox([])
    patch = PATCH.replace("z = 4", "z = '\ufffd'")
    findings = lint_delta(sandbox, "abc1234", patch, changed_lines(patch, []))
    assert "UTF-8" in unavailable(findings)
    assert sandbox.resets == []


def test_a_path_with_a_space_is_quoted():
    patch = NEW_FILE.replace("new.py", "a b.py")
    sandbox = ScriptedSandbox([out(RUFF), CLEAN])
    lint_delta(sandbox, "abc1234", patch, changed_lines(patch, []))
    assert "'./a b.py'" in sandbox.commands[1][-1]


@pytest.mark.parametrize("fix", ["fix", "fix-only"])  # settings that make ruff edit files
@pytest.mark.parametrize(("config", "table"), [("ruff.toml", ""), ("pyproject.toml", "tool.ruff.")])
def test_real_ruff_on_a_git_repo(tmp_path: Path, config: str, table: str, fix: str):
    def git(*args: str) -> str:
        argv = ["git", "-c", "user.email=t@t", "-c", "user.name=t", *args]
        return subprocess.run(
            argv, cwd=tmp_path, check=True, capture_output=True, text=True
        ).stdout.strip()

    top = f"[{table[:-1]}]\n" if table else ""
    (tmp_path / config).write_text(f"{top}{fix} = true\n[{table}lint]\nselect = ['F401', 'F841']\n")
    code = "import os\n\n\ndef f():\n    a = 1\n    return 2\n"
    (tmp_path / "a.py").write_text(code)
    git("init", "-q")
    git("add", "-A")
    git("commit", "-qm", "base")
    base = git("rev-parse", "HEAD")
    sandbox = LocalSandbox(tmp_path)
    sandbox.reset(base, "")
    edited = "import os\n\n\ndef f():\n    a = 3\n    b = 1\n    return 2\n"
    (tmp_path / "a.py").write_text(edited)
    (tmp_path / config).write_text(f"[{table}lint]\nselect = []\n")
    patch = sandbox.diff()

    (finding,) = lint_delta(sandbox, base, patch, changed_lines(patch, []))

    assert (finding.path, finding.line, finding.blocking) == ("a.py", 6, True)
    assert "F841" in finding.detail  # b only: os (unchanged line) and a (edited) are old
    assert (tmp_path / "a.py").read_text() == edited  # ruff fixed nothing
    assert sandbox.diff() == patch
