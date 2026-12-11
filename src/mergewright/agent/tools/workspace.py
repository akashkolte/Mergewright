"""Workspace and the file tools: read_file, search_code, edit_file, write_repro_test.

Paths from the model are untrusted: they are resolved and must stay inside the workspace.
"""

from __future__ import annotations

import fnmatch
import os
import re
from collections.abc import Iterator
from pathlib import Path
from typing import Any

from mergewright.testing import SKIP_DIRS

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
    """Return up to MAX_SEARCH_HITS matches of a regular expression, one per line.

    path limits the search to one file or folder. A long line (generated code, minified data) is
    cut to MAX_SEARCH_LINE_CHARS around each match, and each match gets its own hit: the
    conversation is sent again at every step, so one hit must be small, but a one-line file must
    still show all its matches. If there are more matches, a last entry says so.
    """
    try:
        regex = re.compile(pattern)
    except re.error as exc:
        raise ToolError(f"invalid regular expression {pattern!r}: {exc}") from exc
    hits: list[dict[str, Any]] = []
    for file in _files_to_search(ws, glob, path):
        text = file.read_text(encoding="utf-8", errors="replace")
        for number, line in enumerate(text.splitlines(), start=1):
            for shown in _shown_matches(regex, line):
                if len(hits) == MAX_SEARCH_HITS:
                    note = f"only the first {MAX_SEARCH_HITS} matches are shown; "
                    return [*hits, {"note": note + "narrow the search with path or glob"}]
                hits.append({"path": ws.relative(file), "line": number, "text": shown})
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


def _shown_matches(regex: re.Pattern[str], line: str) -> Iterator[str]:
    """The text to show for the matches in a line: the line once if it is short; in a long line,
    a window for each match that an earlier window does not already show."""
    if len(line.strip()) <= MAX_SEARCH_LINE_CHARS:
        if regex.search(line):
            yield line.strip()
        return
    shown_to = 0
    for match in regex.finditer(line):
        if match.start() < shown_to:
            continue
        text, shown_to = _cut_line(match)
        yield text


def _cut_line(match: re.Match[str]) -> tuple[str, int]:
    """A window of a long line centered on the match, and where the window ends in the line."""
    line = match.string.strip()
    indent = len(match.string) - len(match.string.lstrip())
    margin = max(MAX_SEARCH_LINE_CHARS - (match.end() - match.start()), 0) // 2
    start = min(match.start() - indent - margin, len(line) - MAX_SEARCH_LINE_CHARS)
    start = max(start, 0)
    end = start + MAX_SEARCH_LINE_CHARS
    before = "[truncated] " if start > 0 else ""
    after = " [truncated]" if end < len(line) else ""
    return before + line[start:end] + after, indent + end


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
