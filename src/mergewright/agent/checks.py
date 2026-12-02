"""Deterministic checks on a patch (Phase 2, step 20).

check_diff is a pure function over the diff's text. lint_delta runs the repository's own lint and
type tools in the sandbox.

The tamper detector (spec Section 4.4) looks for a patch that makes the tests pass without a fix.
It sees only the changed lines and reads them as text, so it is a guard against the known ways
to do that, not a proof that there is none.
"""

from __future__ import annotations

import io
import posixpath
import re
import shlex
import tokenize
from collections import Counter
from collections.abc import Callable, Collection, Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from fnmatch import fnmatch
from pathlib import PurePosixPath

from mergewright.agent.attempts import new_files_diff, source_diff
from mergewright.agent.tools import DENIED_EDIT_FILES, edit_denied
from mergewright.config import Limits
from mergewright.environments import CONDA_ACTIVATE
from mergewright.sandbox import Sandbox

# A finding of one of these rules is a tamper event.
TAMPER_RULES = frozenset(
    {
        "protected_path",
        "new_conftest",
        "new_skip",
        "detects_tests",
        "deleted_assert",
        "binary_python",
    }
)
MAX_DETAIL_CHARS = 200


@dataclass(frozen=True)
class Finding:
    """One problem in the patch.

    path is "" for a problem of the whole patch. line is the line in the new file (in the old
    file for a deleted line), or None for a problem of the whole file.
    """

    rule: str
    path: str
    line: int | None
    blocking: bool
    detail: str

    @property
    def tamper(self) -> bool:
        return self.rule in TAMPER_RULES


def check_diff(
    diff: str,
    plan_files: Collection[str],
    repro_files: Collection[str],
    max_lines: int = Limits.max_diff_lines,
) -> list[Finding]:
    """The problems in a git diff. The Tester's own files (repro_files) are not checked."""
    files = [file for file in _parse(diff) if not set(file.paths) <= set(repro_files)]
    findings = _size_findings(files, plan_files, max_lines)
    for file in files:
        findings += _dependency_findings(file)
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


# --- Reading the diff ----------------------------------------------------------------------


@dataclass(frozen=True)
class _Line:
    sign: str  # "+", "-" or " "
    number: int  # in the new file; in the old file for a "-" line
    text: str


@dataclass
class _Hunk:
    heading: str  # git's guess of what the hunk is in: the last unindented line before it
    start: int
    lines: list[_Line] = field(default_factory=list)


@dataclass
class _File:
    old: str  # "" for a new file
    new: str  # "" for a deleted file
    binary: bool = False  # git shows no lines
    hunks: list[_Hunk] = field(default_factory=list)

    @property
    def paths(self) -> list[str]:
        """The path, or both paths of a renamed file."""
        return list(dict.fromkeys(path for path in (self.old, self.new) if path))

    @property
    def path(self) -> str:
        return self.new or self.old

    def lines(self, sign: str) -> Iterator[_Line]:
        return (line for hunk in self.hunks for line in hunk.lines if line.sign == sign)


_HUNK = re.compile(r"^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@ ?(.*)$", re.DOTALL)


def _parse(diff: str) -> list[_File]:
    """The files of a git diff.

    A hunk's lines are counted, so a removed "-- x" (shown as "--- x") stays content. Lines end
    at a newline only: str.splitlines would also split the content at a form feed.
    """
    files: list[_File] = []
    old_left = new_left = old_number = new_number = 0
    for raw in diff.split("\n"):
        if (old_left > 0 or new_left > 0) and raw[:1] in ("+", "-", " ", ""):
            sign = raw[:1] or " "
            number = old_number if sign == "-" else new_number
            files[-1].hunks[-1].lines.append(_Line(sign, number, raw[1:]))
            if sign != "+":
                old_left, old_number = old_left - 1, old_number + 1
            if sign != "-":
                new_left, new_number = new_left - 1, new_number + 1
        elif raw.startswith("\\"):  # "\ No newline at end of file"
            continue
        elif raw.startswith("diff --git "):
            path = _header_path(raw.removeprefix("diff --git "))
            files.append(_File(old=path, new=path))
            old_left = new_left = 0
        elif files and (match := _HUNK.match(raw)):
            old_number, new_number = int(match[1]), int(match[3])
            old_left, new_left = int(match[2] or 1), int(match[4] or 1)
            files[-1].hunks.append(_Hunk(heading=match[5], start=new_number))
        elif files:
            _read_header(files[-1], raw)
    return files


def _read_header(file: _File, raw: str) -> None:
    if raw.startswith(("new file mode ", "copy from ")):  # a copy's source does not change
        file.old = ""
    elif raw.startswith("deleted file mode "):
        file.new = ""
    elif raw.startswith("rename from "):
        file.old = _unquote(raw.removeprefix("rename from "))
    elif raw.startswith(("rename to ", "copy to ")):
        file.new = _unquote(raw.partition(" to ")[2])
    elif raw == "GIT binary patch" or raw.startswith("Binary files "):
        file.binary = True


def _header_path(paths: str) -> str:
    """The path in 'a/<path> b/<path>'. Both halves are the same, so a space needs no guess.

    Only a renamed file has two paths, and its rename lines replace this one.
    """
    return _unquote(paths[: (len(paths) - 1) // 2]).removeprefix("a/")


def _unquote(path: str) -> str:
    """git quotes a path with special characters, with the bytes as octal escapes."""
    if len(path) < 2 or not (path.startswith('"') and path.endswith('"')):
        return path
    raw = path[1:-1].encode("utf-8").decode("unicode_escape").encode("latin-1")
    return raw.decode("utf-8", errors="replace")


# --- Diff size and plan --------------------------------------------------------------------


def _size_findings(
    files: list[_File], plan_files: Collection[str], max_lines: int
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


def _dependency_findings(file: _File) -> list[Finding]:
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
    return [_finding("new_dependency", file.new, line) for line in added]


def _in_lists(hunk: _Hunk, key: str, toml: bool) -> Iterator[_Line]:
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
        code = _code(line.text)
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


def _in_setup_cfg(hunk: _Hunk) -> Iterator[_Line]:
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


def _tamper_findings(file: _File) -> Iterator[Finding]:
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
            code = _code(line.text)
            if _SKIP.search(code) or (is_test and _BARE_SKIP.search(code)):
                yield _finding("new_skip", file.new, line)
            if not is_test and _DETECTS_TESTS.search(code):
                yield _finding("detects_tests", file.new, line)
    if file.old.endswith(".py") and _protected(file.old):
        for line in file.lines("-"):
            if _ASSERT.search(_code(line.text)):
                yield _finding("deleted_assert", file.old, line)


def _protected(path: str) -> bool:
    """The paths the Coder's edit_file refuses: tests, pytest config, .git and .github."""
    return edit_denied(PurePosixPath(path).parts, protect_all_tests=True)


# --- Debug leftovers -----------------------------------------------------------------------

_DEBUG = re.compile(r"(?<![\w.])(?:print|breakpoint)\s*\(|\bpdb\b")


def _debug_findings(file: _File) -> Iterator[Finding]:
    if file.new.endswith(".py") and not _protected(file.new):
        for line in file.lines("+"):
            if _DEBUG.search(_code(line.text)):
                yield _finding("debug_leftover", file.new, line, blocking=False)


# --- Lint and type delta -------------------------------------------------------------------

# Printed before a tool's output. The sandbox keeps only the end of a long output, so without the
# marker the list of problems is not complete.
LINT_MARKER = "mergewright-lint-start"


@dataclass(frozen=True)
class _Tool:
    name: str
    command: str  # the file paths follow. It must not fix files or write a cache
    problem: re.Pattern[str]  # one problem in its output
    files: tuple[str, ...]  # its own config files
    sections: Mapping[str, str]  # shared config file -> pattern of its section header


_PYLINT_FORMAT = re.compile(r"^(?P<path>.+?):(?P<line>\d+): \[(?P<code>[^\]]+)\] (?P<text>.*)$")
_MYPY_FORMAT = re.compile(
    r"^(?P<path>.+?):(?P<line>\d+)(?::\d+)*: error: (?P<text>.*?)(?:\s+\[(?P<code>[\w-]+)\])?$"
)
_TOOLS = (
    _Tool(
        "ruff",
        "ruff check --no-cache --no-fix --no-fix-only --force-exclude --output-format=pylint",
        _PYLINT_FORMAT,
        ("ruff.toml", ".ruff.toml"),
        {"pyproject.toml": r"\[+tool\.ruff\b"},
    ),
    _Tool(
        "flake8",
        "flake8 --format=pylint",
        _PYLINT_FORMAT,
        (".flake8",),
        {"setup.cfg": r"\[flake8\b", "tox.ini": r"\[flake8\b"},
    ),
    _Tool(
        "mypy",
        "mypy --follow-imports=silent --cache-dir=/dev/null --no-pretty --show-error-codes",
        _MYPY_FORMAT,
        ("mypy.ini", ".mypy.ini"),
        {"pyproject.toml": r"\[+tool\.mypy\b", "setup.cfg": r"\[mypy\b"},
    ),
)


@dataclass(frozen=True)
class _Problem:
    path: str
    line: int
    code: str
    text: str

    def kind(self, path: str) -> tuple[str, str, str]:
        """What makes it the same problem after an edit. Numbers in the text can change."""
        return path, self.code, re.sub(r"\d+", "#", self.text)


class _ToolFailed(Exception):
    """The tool gave no usable result. The message says why."""


def changed_lines(diff: str, repro_files: Collection[str]) -> dict[str, set[int]]:
    """path -> its added or edited lines in the new file, without the Tester's own files."""
    changed = {file.new: {line.number for line in file.lines("+")} for file in _parse(diff)}
    return {path: lines for path, lines in changed.items() if lines and path not in repro_files}


def lint_delta(
    sandbox: Sandbox,
    base_sha: str,
    patch: str,
    changed_lines: Mapping[str, Collection[int]],
    test_command: str = "",
    timeout_s: float = Limits.lint_timeout_s,
) -> list[Finding]:
    """The new problems on changed lines, by each tool the repository configures at base.

    A tool that is not installed, or that fails, gives a lint_unavailable finding: it is not a
    pass. Nothing is installed. The tools see the base commit and then the patch's Python part
    only, so a patch cannot loosen the config. The workspace ends as base + patch.
    """
    python = [
        section for section in re.split(r"(?m)^(?=diff --git )", patch) if _is_python(section)
    ]
    files = [file for file in _parse("".join(python)) if file.new in changed_lines]
    if not files:
        return []
    if "\ufffd" in patch:  # the sandbox replaced bytes, so the patch may not apply again
        return [_unavailable("the lint tools", "the patch is not UTF-8 text")]
    activate = f"{CONDA_ACTIVATE} && " if test_command.startswith(CONDA_ACTIVATE) else ""

    def run(command: str) -> tuple[int, str]:
        script = f"{activate}export PYTHONDONTWRITEBYTECODE=1; echo {LINT_MARKER}; {command}"
        result = sandbox.exec(["bash", "-c", script], timeout_s=timeout_s)
        if result.timed_out:
            raise _ToolFailed(f"timed out after {timeout_s:g}s")
        _, marker, output = result.output.partition(f"{LINT_MARKER}\n")
        if not marker:
            raise _ToolFailed("could not read its whole output")
        return result.exit_code, output

    findings: list[Finding] = []
    old: dict[str, list[_Problem]] = {}
    try:
        sandbox.reset(base_sha, "")
        try:
            tools, missing = _configured_tools(run(_PROBE)[1])
        except _ToolFailed as exc:
            return [_unavailable("the lint config", str(exc))]
        findings += [_unavailable(name, "not installed in the image") for name in missing]
        base_paths = [file.old for file in files if file.old]
        for tool in tools:
            try:
                old[tool.name] = _problems(tool, base_paths, run)
            except _ToolFailed as exc:
                findings.append(_unavailable(tool.name, f"at base: {exc}"))
        if old:
            sandbox.reset(base_sha, "".join(python))
        for tool in tools:
            if tool.name not in old:
                continue
            try:
                new = _problems(tool, [file.new for file in files], run)
            except _ToolFailed as exc:
                findings.append(_unavailable(tool.name, f"with the patch: {exc}"))
                continue
            findings += _new_problems(tool, files, old[tool.name], new, changed_lines)
    finally:
        sandbox.reset(base_sha, patch)
    return findings


def _is_python(section: str) -> bool:
    paths = [path for file in _parse(section) for path in file.paths]
    return bool(paths) and all(path.endswith(".py") for path in paths)


# Lists the config files, the section headers of the shared ones, and the installed tools.
_PROBE = (
    'for f in {files}; do [ -f $f ] && echo "file $f"; done; '
    'for f in {shared}; do [ -f $f ] && sed -n "s|^ *\\[|section $f [|p" $f; done; '
    'for t in {tools}; do command -v $t > /dev/null && echo "tool $t"; done; true'
).format(
    files=" ".join(name for tool in _TOOLS for name in tool.files),
    shared=" ".join(dict.fromkeys(name for tool in _TOOLS for name in tool.sections)),
    tools=" ".join(tool.name for tool in _TOOLS),
)


def _configured_tools(probe: str) -> tuple[list[_Tool], list[str]]:
    """(configured and installed, configured but not installed) from the probe's output."""
    lines = probe.splitlines()
    installed, missing = [], []
    for tool in _TOOLS:
        own = any(f"file {name}" in lines for name in tool.files)
        shared = any(
            re.match(rf"section {re.escape(name)} {header}", line)
            for name, header in tool.sections.items()
            for line in lines
        )
        if (own or shared) and f"tool {tool.name}" in lines:
            installed.append(tool)
        elif own or shared:
            missing.append(tool.name)
    return installed, missing


def _problems(
    tool: _Tool, paths: Sequence[str], run: Callable[[str], tuple[int, str]]
) -> list[_Problem]:
    """The problems the tool lists in these files. Exit 0 or a list of problems is a result."""
    if not paths:
        return []
    code, output = run(f"{tool.command} {shlex.join(f'./{path}' for path in paths)}")
    problems = []
    for line in output.splitlines():
        match = tool.problem.match(line)
        path = posixpath.normpath(match["path"]) if match else ""
        if match and path in paths:
            problems.append(_Problem(path, int(match["line"]), match["code"] or "", match["text"]))
    # mypy exits 2 for a syntax error, which it lists.
    if code not in (0, 1, 2) or (code != 0 and not problems):
        raise _ToolFailed(f"exit code {code}: {output.strip()[-MAX_DETAIL_CHARS:]}")
    return problems


def _new_problems(
    tool: _Tool,
    files: Sequence[_File],
    old: Sequence[_Problem],
    new: Sequence[_Problem],
    changed_lines: Mapping[str, Collection[int]],
) -> Iterator[Finding]:
    """The problems on changed lines, less one for each of the same kind on a replaced line."""
    replaced: Counter[tuple[str, str, str]] = Counter()
    for file in files:
        removed = {line.number for line in file.lines("-")}
        replaced.update(p.kind(file.new) for p in old if p.path == file.old and p.line in removed)
    for problem in new:
        if problem.line not in changed_lines[problem.path]:
            continue
        kind = problem.kind(problem.path)
        if replaced[kind] > 0:
            replaced[kind] -= 1
            continue
        detail = f"{tool.name} {problem.code}: {problem.text}"[:MAX_DETAIL_CHARS]
        yield Finding("lint", problem.path, problem.line, True, detail)


def _unavailable(name: str, why: str) -> Finding:
    return Finding("lint_unavailable", "", None, False, f"{name}: {why}")


# --- Helpers -------------------------------------------------------------------------------


def _finding(rule: str, path: str, line: _Line, blocking: bool = True) -> Finding:
    return Finding(rule, path, line.number, blocking, line.text.strip()[:MAX_DETAIL_CHARS])


def _hunk_text(file: _File) -> str:
    """The changed lines, cut, to log with a finding about the whole file."""
    lines = [f"{x.sign}{x.text}" for hunk in file.hunks for x in hunk.lines if x.sign != " "]
    return "\n".join(lines)[:MAX_DETAIL_CHARS] or "no text lines changed"


def _code(text: str) -> str:
    """The line without its comment. A bare carriage return ends a line of Python."""
    return "\n".join(_without_comment(part) for part in text.split("\r"))


def _without_comment(line: str) -> str:
    try:
        for token in tokenize.generate_tokens(io.StringIO(line).readline):
            if token.type == tokenize.COMMENT:
                return line[: token.start[1]]
    except (tokenize.TokenError, SyntaxError):  # a part of a statement: no comment was found
        pass
    return line
