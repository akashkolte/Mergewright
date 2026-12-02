"""lint_delta: the new lint and type problems on changed lines, by the repository's own tools."""

from __future__ import annotations

import posixpath
import re
import shlex
from collections import Counter
from collections.abc import Callable, Collection, Iterator, Mapping, Sequence
from dataclasses import dataclass

from mergewright.agent.checks.diff_parse import DiffFile, parse_diff
from mergewright.agent.checks.findings import MAX_DETAIL_CHARS, Finding
from mergewright.config import Limits
from mergewright.environments import CONDA_ACTIVATE
from mergewright.sandbox import Sandbox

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
    changed = {file.new: {line.number for line in file.lines("+")} for file in parse_diff(diff)}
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
    files = [file for file in parse_diff("".join(python)) if file.new in changed_lines]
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
    paths = [path for file in parse_diff(section) for path in file.paths]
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
    files: Sequence[DiffFile],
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
