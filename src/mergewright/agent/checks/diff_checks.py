"""check_diff and check_workspace: size, plan, dependency, bug-fix-only, tamper and debug rules."""

from __future__ import annotations

import posixpath
import re
from collections.abc import Collection, Iterator
from fnmatch import fnmatch
from pathlib import PurePosixPath

from mergewright.agent.attempts import new_files_diff, source_diff
from mergewright.agent.checks.diff_parse import (
    DiffFile,
    DiffHunk,
    DiffLine,
    code_of,
    parse_diff,
)
from mergewright.agent.checks.findings import MAX_DETAIL_CHARS, Finding
from mergewright.agent.tools import DENIED_EDIT_FILES, edit_denied
from mergewright.config import Limits


def check_diff(
    diff: str,
    plan_files: Collection[str],
    repro_files: Collection[str],
    max_lines: int = Limits.max_diff_lines,
) -> list[Finding]:
    """The problems in a git diff. The Tester's own files (repro_files) are not checked."""
    files = [file for file in parse_diff(diff) if not set(file.paths) <= set(repro_files)]
    findings = _size_findings(files, plan_files, max_lines)
    for file in files:
        findings += _dependency_findings(file)
        findings += _new_public_api_findings(file)
        findings += _tamper_findings(file)
        findings += _debug_findings(file)
    return findings


def check_workspace(
    diff: str,
    plan_files: Collection[str],
    repro_files: Collection[str],
    max_lines: int = Limits.max_diff_lines,
) -> list[Finding]:
    """check_diff for a diff of the workspace, which also holds files that test runs left behind.

    The Coder has no tool to create or delete a file, so it could not act on a finding about a
    new file. But code it wrote can create one that steers the tests. So for a new file only the
    tamper rules apply, and only to Python files and pytest config files.
    """
    findings = check_diff(source_diff(diff), plan_files, repro_files, max_lines)
    added = check_diff(new_files_diff(diff), plan_files, repro_files, max_lines)
    return findings + [f for f in added if f.tamper and _can_steer_tests(f.path)]


def _can_steer_tests(path: str) -> bool:
    return path.endswith(".py") or PurePosixPath(path).name in DENIED_EDIT_FILES


# --- Diff size and plan --------------------------------------------------------------------


def _size_findings(
    files: list[DiffFile], plan_files: Collection[str], max_lines: int
) -> list[Finding]:
    """A patch over the limit blocks, and then so does each file outside the plan."""
    changed = sum(1 for file in files for sign in "+-" for _ in file.lines(sign))
    too_big = changed > max_lines
    findings = []
    if too_big:
        detail = f"{changed} changed lines, more than {max_lines}"
        findings.append(Finding("diff_size", "", None, True, detail))
    planned = {posixpath.normpath(path) for path in plan_files}
    for path in dict.fromkeys(path for file in files for path in file.paths):
        if path not in planned:
            detail = "the plan does not list this file"
            findings.append(Finding("outside_plan", path, None, too_big, detail))
    return findings


# --- New dependencies ----------------------------------------------------------------------

# A requirement alone on its line, such as 'requests[socks]>=2',
_REQUIREMENT = re.compile(
    r"""^\s+["'][A-Za-z0-9][\w.-]*(\[[^\]]*\])?\s*([<>=!~@;][^"']*)?["'],?$"""
)
_STRING = re.compile(r"\"[^\"]*\"|'[^']*'")
_TABLE = re.compile(r"^\s*\[+\s*([^\[\]]+?)\s*\]+\s*(#.*)?$")


def _dependency_findings(file: DiffFile) -> list[Finding]:
    name = PurePosixPath(file.new).name
    if fnmatch(name, "requirements*.txt"):
        added = [line for line in file.lines("+") if line.text.partition("#")[0].strip()]
    elif name == "pyproject.toml":
        added = [line for hunk in file.hunks for line in _in_lists(hunk, "dependencies", True)]
    elif name == "setup.py":
        added = [line for hunk in file.hunks for line in _in_lists(hunk, "install_requires", False)]
    elif name == "setup.cfg":
        added = [line for hunk in file.hunks for line in _in_setup_cfg(hunk)]
    else:
        return []
    return [finding_at("new_dependency", file.new, line) for line in added]


def _in_lists(hunk: DiffHunk, key: str, toml: bool) -> Iterator[DiffLine]:
    """Added lines that put a string in the bracketed list called key or, in TOML, that add an
    entry to a dependency table.

    When the hunk does not show which list its first lines are in, a line that looks like a
    requirement counts: a missed dependency is worse than a question to the Coder.
    """
    opening = re.compile(rf"\b{key}\b[\"']?\s*[=:]")
    in_table, depth = False, 0  # depth: the open brackets of the list
    in_list = bool(opening.search(hunk.heading))
    unknown = hunk.start > 1 and not in_list
    for line in hunk.lines:
        if line.sign == "-":
            continue
        code = code_of(line.text)
        bare = _STRING.sub("", code)
        table = _TABLE.match(code) if toml else None
        match = opening.search(code)
        if table:
            in_table = "dependenc" in table[1]
            in_list, depth, unknown = False, 0, False
            continue
        value = code
        if match:
            value = code[match.end() :]
            bare = _STRING.sub("", value)
            in_list, depth, unknown = True, 0, False
        elif re.match(r"\s*[\w.-]+\s*=", bare) or bare.strip() in ("]", "],", ")"):
            unknown = False
        is_entry = (in_list and _STRING.search(value)) or (in_table and code.strip(" \t],["))
        if line.sign == "+" and (is_entry or (unknown and _REQUIREMENT.match(code))):
            yield line
        if in_list:
            depth += bare.count("[") - bare.count("]")
            if depth <= 0 and ("]" in bare or (match and "[" not in bare)):
                in_list = False


def _in_setup_cfg(hunk: DiffHunk) -> Iterator[DiffLine]:
    """Added lines that name a requirement under install_requires."""
    in_value = bool(re.match(r"install_requires\s*=", hunk.heading))
    for line in hunk.lines:
        if line.sign == "-":
            continue
        text = line.text.partition("#")[0]
        match = re.match(r"install_requires\s*[=:]", text)
        if match:
            in_value, text = True, text[match.end() :]
        elif text[:1].strip():  # an unindented line ends the value
            in_value = False
        if line.sign == "+" and in_value and text.strip():
            yield line


# --- Bug fixes only ------------------------------------------------------------------------

# A top-level function or class: no indentation, and a public name (no leading underscore).
_PUBLIC_DEF = re.compile(r"(?:async\s+)?(?:def|class)\s+([A-Za-z]\w*)\b")


def _new_public_api_findings(file: DiffFile) -> Iterator[Finding]:
    """A new public top-level function or class in a source file blocks the patch.

    A bug fix changes how existing code behaves; a new public name is a feature. A changed
    signature or body of an existing name is allowed, and so is a new private helper. A
    renamed public name counts, because callers of the old name break.
    """
    if not file.new.endswith(".py") or _protected(file.new):
        return
    removed = {m[1] for line in file.lines("-") if (m := _PUBLIC_DEF.match(line.text))}
    for line in file.lines("+"):
        match = _PUBLIC_DEF.match(line.text)
        if match and match[1] not in removed:
            yield finding_at("new_public_api", file.new, line)


# --- Tamper detector -----------------------------------------------------------------------

_SKIP = re.compile(
    r"\b(?:pytest|mark|unittest)\s*\.\s*(?:skip|skipif|skipIf|skipUnless|xfail)\b"
    r"|@(?:skip|skipif|skipIf|skipUnless|xfail)\b"
    r"|\b(?:skipTest|SkipTest|importorskip)\b"
)
# In a test file, a name that was imported on its own counts too.
_BARE_SKIP = re.compile(r"(?<![\w.])(?:skip|skipif|skipIf|skipUnless|xfail)\s*\(")
_DETECTS_TESTS = re.compile(
    r"PYTEST_CURRENT_TEST"
    r"|^\s*(?:if|elif|while)\b.*\b(?:pytest|sys\.modules)\b"
    r"|(?<!\bfor )\b\w+[\"']?\s+(?:not\s+)?in\s+sys\.modules\b"
    r"|\bsys\.modules\.get\("
    r"|\bsys\.modules\[\s*[\"']_?pytest\b"
    r"|[\"']_?pytest[\"']\s*(?:not\s+in\b|in\b|==|!=)"
    r"|(?:==|!=)\s*[\"']_?pytest[\"']",
    re.MULTILINE,
)
_ASSERT = re.compile(r"^\s*assert\b|\.assert\w+\(|\bpytest\.raises\(", re.MULTILINE)


def _tamper_findings(file: DiffFile) -> Iterator[Finding]:
    conftest = PurePosixPath(file.new).name == "conftest.py" and file.old != file.new
    for path in file.paths:
        if conftest and path == file.new:
            yield Finding("new_conftest", path, None, True, _hunk_text(file))
        elif _protected(path):
            yield Finding("protected_path", path, None, True, _hunk_text(file))
    if file.binary and file.path.endswith(".py"):  # the line rules below cannot read it
        detail = "git shows this Python file as binary, so its lines cannot be checked"
        yield Finding("binary_python", file.path, None, True, detail)
    if file.new.endswith(".py"):
        is_test = _protected(file.new)
        for line in file.lines("+"):
            code = code_of(line.text)
            if _SKIP.search(code) or (is_test and _BARE_SKIP.search(code)):
                yield finding_at("new_skip", file.new, line)
            if not is_test and _DETECTS_TESTS.search(code):
                yield finding_at("detects_tests", file.new, line)
    if file.old.endswith(".py") and _protected(file.old):
        for line in file.lines("-"):
            if _ASSERT.search(code_of(line.text)):
                yield finding_at("deleted_assert", file.old, line)


def _protected(path: str) -> bool:
    """The paths the Coder's edit_file refuses: tests, pytest config, .git and .github."""
    return edit_denied(PurePosixPath(path).parts, protect_all_tests=True)


# --- Debug leftovers -----------------------------------------------------------------------

_DEBUG = re.compile(r"(?<![\w.])(?:print|breakpoint)\s*\(|\bpdb\b")


def _debug_findings(file: DiffFile) -> Iterator[Finding]:
    if file.new.endswith(".py") and not _protected(file.new):
        for line in file.lines("+"):
            if _DEBUG.search(code_of(line.text)):
                yield finding_at("debug_leftover", file.new, line, blocking=False)


def _hunk_text(file: DiffFile) -> str:
    """The changed lines, cut, to log with a finding about the whole file."""
    lines = [f"{x.sign}{x.text}" for hunk in file.hunks for x in hunk.lines if x.sign != " "]
    return "\n".join(lines)[:MAX_DETAIL_CHARS] or "no text lines changed"


def finding_at(rule: str, path: str, line: DiffLine, blocking: bool = True) -> Finding:
    return Finding(rule, path, line.number, blocking, line.text.strip()[:MAX_DETAIL_CHARS])
