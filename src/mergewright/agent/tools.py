"""The agent's tools and the registry that validates and runs them.

The Coder's file tools work on the host workspace, which is bind-mounted into the sandbox.
Paths from the model are untrusted: they are resolved and must stay inside the workspace. Tool
failures are returned as results, never raised to the graph, so a bad tool call cannot crash a
run. run_tests runs the test command inside the sandbox, never on the host: the Validator runs
the whole suite, and the Coder runs chosen existing tests while it works.
"""

from __future__ import annotations

import fnmatch
import json
import os
import re
import shlex
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from mergewright.agent.planner import Plan
from mergewright.sandbox import Sandbox
from mergewright.testing import SKIP_DIRS, confirm_failures, gate, run_tests

MAX_READ_BYTES = 200_000
MAX_READ_LINES = 400
MAX_SEARCH_HITS = 50
MAX_SEARCH_LINE_CHARS = 300
DENIED_EDIT_DIRS = {".git", ".github", "tests"}
# conftest.py and the files pytest reads its config from: an edit could skip the failing tests.
DENIED_EDIT_FILES = {
    "conftest.py",
    "pytest.ini",
    ".pytest.ini",
    "pytest.toml",
    ".pytest.toml",
    "pyproject.toml",
    "setup.cfg",
    "tox.ini",
}


REPRO_TEST_FILE = "test_mergewright_repro.py"  # the Tester's one test file (Phase 2, LLD L1)


class ToolError(Exception):
    """A tool could not do what was asked. The message goes back to the model."""


class Workspace:
    """A directory the tools may read and change. Nothing outside it is reachable.

    protect_all_tests: Base's guard protects tests/ folders and test_*.py files only. Phase 2
    systems set this to also protect test/ folders and *_test.py files, so the Coder cannot
    edit the tests of any common layout (LLD L12). Base keeps its guard: it is frozen.
    """

    def __init__(self, root: Path, protect_all_tests: bool = False) -> None:
        self.root = root.resolve()
        self.protect_all_tests = protect_all_tests

    def resolve(self, path: str) -> Path:
        if not path or Path(path).is_absolute():
            raise ToolError(f"path must be relative to the repository root: {path!r}")
        target = (self.root / path).resolve()
        if not target.is_relative_to(self.root):
            raise ToolError(f"path is outside the repository: {path!r}")
        return target

    def relative(self, target: Path) -> str:
        return target.relative_to(self.root).as_posix()


# --- Tools ---------------------------------------------------------------------------------


def read_file(ws: Workspace, path: str, start: int | None = None, end: int | None = None) -> str:
    """Return lines start..end (1-based, inclusive) of a file, with line numbers.

    A note after the lines says if the read was cut short, or if it reached the last line, so
    the model does not read past the end again and again.
    """
    target = ws.resolve(path)
    if not target.is_file():
        raise ToolError(f"file not found: {path}")
    data = target.read_bytes()
    if b"\0" in data[:8000]:
        raise ToolError(f"binary file: {path}")
    lines = data[:MAX_READ_BYTES].decode("utf-8", errors="replace").splitlines()
    first = max(start or 1, 1)
    if first > len(lines):
        raise ToolError(f"start line {first} is past the end of {path} ({len(lines)} lines)")
    wanted_last = min(end or len(lines), len(lines))
    last = min(wanted_last, first + MAX_READ_LINES - 1)
    truncated = len(data) > MAX_READ_BYTES or last < wanted_last
    body = "\n".join(f"{n:>4}  {lines[n - 1]}" for n in range(first, last + 1))
    if truncated:
        return body + "\n[truncated]"
    if last == len(lines):
        return body + f"\n[end of file: {len(lines)} lines]"
    return body


def search_code(
    ws: Workspace, pattern: str, glob: str = "*.py", path: str | None = None
) -> list[dict[str, Any]]:
    """Return up to MAX_SEARCH_HITS lines that match a regular expression.

    path limits the search to one file or folder. A long line (generated code, data) is cut to
    MAX_SEARCH_LINE_CHARS: the conversation is sent again at every step, so one hit must be small.
    If there are more matches, a last entry says so.
    """
    try:
        regex = re.compile(pattern)
    except re.error as exc:
        raise ToolError(f"invalid regular expression {pattern!r}: {exc}") from exc
    hits: list[dict[str, Any]] = []
    for file in _files_to_search(ws, glob, path):
        text = file.read_text(encoding="utf-8", errors="replace")
        for number, line in enumerate(text.splitlines(), start=1):
            match = regex.search(line)
            if match is None:
                continue
            if len(hits) == MAX_SEARCH_HITS:
                note = f"only the first {MAX_SEARCH_HITS} matches are shown; "
                return [*hits, {"note": note + "narrow the search with path or glob"}]
            hits.append({"path": ws.relative(file), "line": number, "text": _cut_line(match)})
    return hits


def _files_to_search(ws: Workspace, glob: str, path: str | None) -> Iterator[Path]:
    """The file at path, or the files under it (default: the repository) that match glob.

    A glob without "/" matches the file name. A glob with "/" matches the path relative to the
    repository root; "**/" at its start also matches a file at the root.
    """
    globs = (glob,) if "/" not in glob else (glob, glob.removeprefix("**/"))
    start = ws.resolve(path) if path else ws.root
    if not start.exists():
        raise ToolError(f"path not found: {path}")
    if start.is_file():
        yield start
        return
    for dirpath, dirnames, filenames in os.walk(start):
        dirnames[:] = sorted(d for d in dirnames if d not in SKIP_DIRS)
        for name in sorted(filenames):
            file = Path(dirpath) / name
            # A symlink can be broken or a loop (is_file is False; resolve can raise on a loop),
            # or point outside the workspace.
            target = name if "/" not in glob else ws.relative(file)
            if not any(fnmatch.fnmatch(target, g) for g in globs) or not file.is_file():
                continue
            if file.resolve().is_relative_to(ws.root):
                yield file


def _cut_line(match: re.Match[str]) -> str:
    """The stripped line of a match. A long line is cut to a window centered on the match."""
    line = match.string.strip()
    if len(line) <= MAX_SEARCH_LINE_CHARS:
        return line
    indent = len(match.string) - len(match.string.lstrip())
    margin = max(MAX_SEARCH_LINE_CHARS - (match.end() - match.start()), 0) // 2
    start = min(match.start() - indent - margin, len(line) - MAX_SEARCH_LINE_CHARS)
    start = max(start, 0)
    end = start + MAX_SEARCH_LINE_CHARS
    before = "[truncated] " if start > 0 else ""
    after = " [truncated]" if end < len(line) else ""
    return before + line[start:end] + after


def edit_file(ws: Workspace, path: str, old: str, new: str) -> str:
    """Replace the one exact occurrence of old with new. Tests, test config and CI are denied."""
    target = ws.resolve(path)
    if edit_denied(Path(ws.relative(target)).parts, ws.protect_all_tests):
        raise ToolError(
            f"editing {path} is not allowed (tests, pytest config, .git and .github are protected)"
        )
    if not target.is_file():
        raise ToolError(f"file not found: {path}")
    if not old:
        raise ToolError("old must not be empty")
    source = target.read_text(encoding="utf-8")
    count = source.count(old)
    if count == 0:
        raise ToolError(f"old text not found in {path}; " + _whitespace_hint(source, old))
    if count > 1:
        raise ToolError(f"old text found {count} times in {path}; include more context")
    target.write_text(source.replace(old, new), encoding="utf-8")
    return f"edited {path}: replaced {old.count(chr(10)) + 1} line(s)"


def edit_denied(parts: tuple[str, ...], protect_all_tests: bool) -> bool:
    """True if edit_file must refuse this path (given as its parts, relative to the root)."""
    folders, filename = parts[:-1], parts[-1]
    if DENIED_EDIT_DIRS.intersection(folders) or filename in DENIED_EDIT_FILES:
        return True
    if filename.startswith("test_"):
        return True
    if protect_all_tests:  # the layouts Base's guard misses: test/ folders and *_test.py
        return "test" in folders or filename.endswith("_test.py")
    return False


def _whitespace_hint(source: str, old: str) -> str:
    """Show the file's exact text when old differs from it only in whitespace, else ask to copy.

    Models copy read_file output with the spaces after the line number added to the indentation
    (Phase 1 pilot: 12 of 14 edits failed so). The hint gives the exact text to copy; the edit
    itself stays exact, so no whitespace is ever guessed.
    """
    wanted = [line.strip() for line in old.strip("\n").splitlines()]
    lines = source.splitlines()
    if not any(wanted):
        return "read the file and copy it exactly"
    starts = [
        i
        for i in range(len(lines) - len(wanted) + 1)
        if [line.strip() for line in lines[i : i + len(wanted)]] == wanted
    ]
    if len(starts) != 1:
        return "read the file and copy it exactly"
    first, last = starts[0] + 1, starts[0] + len(wanted)
    exact = "\n".join(lines[first - 1 : last])
    return (
        f"lines {first}-{last} match it except for whitespace. Their exact text (no line "
        f"numbers; read_file's line numbers and the two spaces after them are not part of the "
        f"file) is between the markers:\n<<<\n{exact}\n>>>"
    )


def write_repro_test(ws: Workspace, path: str, content: str) -> str:
    """Create or overwrite the Tester's reproduction test file.

    The Tester may write one file only, named REPRO_TEST_FILE, in a folder that already holds
    the repository's tests. The repo's conftest.py fixtures then apply to it, as to any of its
    tests. It cannot create folders or touch any other file.
    """
    if ".." in Path(path).parts:
        raise ToolError(f"path must not contain '..': {path!r}")
    target = ws.resolve(path)  # refuses absolute paths and symlinks that lead outside
    if target.name != REPRO_TEST_FILE:
        raise ToolError(f"the test file must be named {REPRO_TEST_FILE}, not {target.name!r}")
    elsewhere = [
        ws.relative(file) for file in ws.root.rglob(REPRO_TEST_FILE) if file.resolve() != target
    ]
    if elsewhere:
        raise ToolError(f"you already wrote {elsewhere[0]}; overwrite that file, not a second one")
    if not _holds_tests(target.parent):
        raise ToolError(
            f"{ws.relative(target.parent)} holds no test files; put {REPRO_TEST_FILE} in a "
            "folder that already holds the repository's tests"
        )
    if len(content.encode("utf-8")) > MAX_READ_BYTES:
        raise ToolError(f"the test file is larger than {MAX_READ_BYTES} bytes")
    target.write_text(content, encoding="utf-8")
    return f"wrote {ws.relative(target)} ({len(content.splitlines())} lines)"


def _holds_tests(folder: Path) -> bool:
    """True if the folder exists and holds a pytest file (test_*.py or *_test.py) of the repo."""
    if not folder.is_dir():
        return False
    return any(
        file.is_file()
        and file.name != REPRO_TEST_FILE
        and file.suffix == ".py"
        and (file.name.startswith("test_") or file.name.endswith("_test.py"))
        for file in folder.iterdir()
    )


# --- Registry ------------------------------------------------------------------------------


class ToolArgs(BaseModel):
    """The arguments of a tool. An unknown argument is an error: dropped, it changes the call.

    planner.Plan (submit_plan's arguments) cannot use this class, so it sets the same config.
    """

    model_config = ConfigDict(extra="forbid")


class ReadFileArgs(ToolArgs):
    path: str = Field(description="File path relative to the repository root")
    start: int | None = Field(default=None, description="First line (1-based)")
    end: int | None = Field(default=None, description="Last line (inclusive)")


class SearchCodeArgs(ToolArgs):
    pattern: str = Field(description="Python regular expression to search for")
    glob: str = Field(
        default="*.py",
        description="File name pattern, for example *.py, or path pattern relative to the "
        "repository root, for example tests/*.py",
    )
    path: str | None = Field(
        default=None,
        description="File or folder to search, relative to the repository root (default: all)",
    )


class EditFileArgs(ToolArgs):
    path: str = Field(description="File path relative to the repository root")
    old: str = Field(description="Exact text to replace; must occur exactly once")
    new: str = Field(description="Replacement text")


class WriteReproTestArgs(ToolArgs):
    path: str = Field(
        description=f"Where to write {REPRO_TEST_FILE}, relative to the repository root, in a "
        f"folder that already holds tests, for example tests/{REPRO_TEST_FILE}"
    )
    content: str = Field(
        description="The whole file: pytest tests that fail now, because of the bug"
    )


class RunTestsArgs(ToolArgs):
    test_ids: list[str] = Field(
        default_factory=list,
        description="Test files or pytest node ids, for example tests/test_x.py::test_y; "
        "empty runs the whole suite",
    )


MAX_LISTED_TESTS = 20  # failing ids shown to the Coder; the log tail follows


def run_tests_for_coder(
    sandbox: Sandbox,
    command: str,
    raw_args: str,
    timeout_s: float,
    known_failing: frozenset[str] = frozenset(),
) -> ToolResult:
    """The Coder's in-loop test run: existing tests only, chosen by id. Not the gate.

    Ids are passed as pytest arguments, shell-quoted; one that starts with "-" (an option)
    is refused, so the model cannot change how pytest runs. The answer starts with the
    verdict the gate would give and keeps tests that already failed at base apart.
    """
    try:
        args = RunTestsArgs.model_validate(json.loads(raw_args or "{}"))
    except (json.JSONDecodeError, ValidationError) as exc:
        return _invalid_args("run_tests", RunTestsArgs, exc)
    bad = [test for test in args.test_ids if not test.strip() or test.startswith("-")]
    if bad:
        return ToolResult(False, f"not a test file or node id: {bad}")
    base_command = command
    if args.test_ids:
        command = f"{command} {shlex.join(args.test_ids)}"
    report = run_tests(sandbox, command, timeout_s=timeout_s)
    if report.timed_out:
        return ToolResult(True, f"tests timed out after {timeout_s}s; run fewer tests")
    failing = report.failures + report.errors
    old = [t for t in failing if t in known_failing]
    problems, flaky = confirm_failures(
        sandbox, base_command, gate(report, known_failing), timeout_s
    )
    new = [t for t in failing if t in problems]
    counts = f"{report.num_passed} passed, {report.num_failed} failed, {report.num_errors} errors."
    if not problems:
        verdict = "All selected tests passed." if not failing else "No new failures."
        lines = [f"{verdict} {counts}", "If your fix is complete, call finish."]
    elif new:
        lines = [f"New failures: {len(new)}. {counts}", _listed("Failing now", new)]
    else:  # nothing listed failed, but pytest did not pass: no test ran, or a crash
        lines = [f"Not a pass: {problems[0]}. {counts}"]
    if old:
        lines.append(_listed("Already failing before your change (not caused by you)", old))
    if flaky:
        lines.append(_listed("Failed, then passed when re-run alone (flaky; ignored)", flaky))
    if problems:
        lines.append(f"Output (last lines):\n{report.log_tail}")
    return ToolResult(True, "\n".join(lines))


def _listed(title: str, tests: list[str]) -> str:
    shown = "\n".join(f"- {test}" for test in tests[:MAX_LISTED_TESTS])
    more = len(tests) - MAX_LISTED_TESTS
    return f"{title}:\n{shown}" + (f"\n... and {more} more" if more > 0 else "")


class FinishArgs(ToolArgs):
    summary: str = Field(default="", description="One paragraph: the cause and your change")


def finish(ws: Workspace, summary: str = "") -> str:
    """End the Coder's turn. The graph routes to the Validator; this only acknowledges the call."""
    return "finished; the test suite runs now"


class SubmitTestArgs(ToolArgs):
    summary: str = Field(default="", description="One sentence: what your test checks")


def submit_test(ws: Workspace, summary: str = "") -> str:
    """End the Tester's turn. The graph then runs the reproduction check on the test file."""
    return "submitted; the reproduction check runs now"


def submit_plan(ws: Workspace, **plan: Any) -> str:
    """End the Planner's turn. Plan has checked the fields; the graph then runs the scope check."""
    return "submitted; the scope check runs now"


class DisputeTestArgs(ToolArgs):
    reason: str = Field(description="Why the reproduction test itself is wrong, with evidence")


def dispute_test(ws: Workspace, reason: str) -> str:
    """The Coder says the Tester's test is wrong. The b_t graph ends the run (TEST_DISPUTED)."""
    return "dispute recorded; the run ends"


class PlanWrongArgs(ToolArgs):
    reason: str = Field(description="Why the plan cannot fix the bug, with evidence from the code")


def plan_wrong(ws: Workspace, reason: str) -> str:
    """The Coder says the plan is wrong. The b_tp graph sends the run back to the Planner, once."""
    return "recorded; the Planner plans again"


@dataclass(frozen=True)
class ToolSpec:
    name: str
    description: str
    args_model: type[BaseModel]
    run: Callable[..., Any] | None  # None: needs the sandbox, so the graph runs it

    def schema(self) -> dict[str, Any]:
        """OpenAI-style function schema for the chat completions `tools` parameter."""
        params = self.args_model.model_json_schema()
        params.pop("title", None)
        return {
            "type": "function",
            "function": {"name": self.name, "description": self.description, "parameters": params},
        }


TOOLS: dict[str, ToolSpec] = {
    spec.name: spec
    for spec in (
        ToolSpec("read_file", "Read lines of a file, with line numbers.", ReadFileArgs, read_file),
        ToolSpec(
            "search_code",
            "Search the repository for lines matching a regular expression.",
            SearchCodeArgs,
            search_code,
        ),
        ToolSpec(
            "edit_file",
            "Replace one exact occurrence of old text with new text in a file.",
            EditFileArgs,
            edit_file,
        ),
        ToolSpec(
            "write_repro_test",
            f"Create or overwrite your reproduction test file. Only {REPRO_TEST_FILE}, in a "
            "folder that already holds the repository's tests.",
            WriteReproTestArgs,
            write_repro_test,
        ),
        ToolSpec(
            "run_tests",
            "Run existing tests (chosen files or node ids, or the whole suite) on your change "
            "and get the pass/fail counts, the failing ids and the output tail.",
            RunTestsArgs,
            None,  # runs in the sandbox: the graph calls run_tests_for_coder
        ),
        ToolSpec(
            "submit_test",
            "Call when your test file is ready: every test in it fails now, because of the "
            "bug. The test file is then run 3 times on the current code to check it.",
            SubmitTestArgs,
            submit_test,
        ),
        ToolSpec(
            "submit_plan",
            "Call when your plan is ready. The scope check then decides if the run may fix the "
            "bug, or if the fix is too big and only the plan is reported.",
            Plan,
            submit_plan,
        ),
        ToolSpec(
            "dispute_test",
            "Call only if you are sure the reproduction test itself is wrong, not your code. "
            "First change the code and run the reproduction test. The run then ends.",
            DisputeTestArgs,
            dispute_test,
        ),
        ToolSpec(
            "plan_wrong",
            "Call only if you are sure the plan cannot fix the bug. The Planner then plans again, "
            "once in a run, and the code goes back to its start.",
            PlanWrongArgs,
            plan_wrong,
        ),
        ToolSpec(
            "finish",
            "Call when the fix is complete. The repository's full test suite then runs as the "
            "final check; if tests fail, you get the failures.",
            FinishArgs,
            finish,
        ),
    )
}

CODER_TOOLS = ("read_file", "search_code", "edit_file", "run_tests", "finish")
# The Coder in b_t (Phase 2) may also say that the Tester's test is wrong.
BT_CODER_TOOLS = (*CODER_TOOLS, "dispute_test")
# The Coder in b_tp (step 19) may also say that the Planner's plan is wrong.
BTP_CODER_TOOLS = (*BT_CODER_TOOLS, "plan_wrong")
# The Coder in s0 (the ablation with no execution feedback) cannot run tests.
S0_CODER_TOOLS = tuple(name for name in CODER_TOOLS if name != "run_tests")
# The Tester writes its one test file but never edits the repository's code (Phase 2).
TESTER_TOOLS = ("read_file", "search_code", "run_tests", "write_repro_test", "submit_test")
# The Planner only reads, then submits its plan (Phase 2, step 19).
PLANNER_TOOLS = ("read_file", "search_code", "submit_plan")


@dataclass
class ToolResult:
    ok: bool
    output: str


def execute(name: str, raw_args: str, ws: Workspace, allowed: tuple[str, ...]) -> ToolResult:
    """Validate and run one tool call from the model. Every failure becomes an error result."""
    if name not in TOOLS:
        return ToolResult(False, f"unknown tool {name!r}; available: {', '.join(allowed)}")
    if name not in allowed:
        return ToolResult(False, f"tool {name!r} is not allowed for this agent")
    spec = TOOLS[name]
    if spec.run is None:
        return ToolResult(False, f"tool {name!r} runs in the sandbox, not on the workspace")
    try:
        args = spec.args_model.model_validate(json.loads(raw_args or "{}"))
    except (json.JSONDecodeError, ValidationError) as exc:
        return _invalid_args(name, spec.args_model, exc)
    try:
        result = spec.run(ws, **args.model_dump())
    except ToolError as exc:
        return ToolResult(False, str(exc))
    if isinstance(result, list):
        return ToolResult(True, json.dumps(result))
    return ToolResult(True, str(result))


def _invalid_args(name: str, model: type[BaseModel], exc: Exception) -> ToolResult:
    """The error for arguments that do not fit the tool. Pydantic does not list the valid ones."""
    valid = ", ".join(model.model_fields)
    return ToolResult(False, f"invalid arguments for {name}: {exc}\nThe valid arguments: {valid}")
