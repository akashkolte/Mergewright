"""Reading a git diff: its files, hunks and lines, and the code of a changed line."""

from __future__ import annotations

import io
import re
import tokenize
from collections.abc import Iterator
from dataclasses import dataclass, field


@dataclass(frozen=True)
class DiffLine:
    sign: str  # "+", "-" or " "
    number: int  # in the new file; in the old file for a "-" line
    text: str


@dataclass
class DiffHunk:
    heading: str  # git's guess of what the hunk is in: the last unindented line before it
    start: int
    lines: list[DiffLine] = field(default_factory=list)


@dataclass
class DiffFile:
    old: str  # "" for a new file
    new: str  # "" for a deleted file
    binary: bool = False  # git shows no lines
    hunks: list[DiffHunk] = field(default_factory=list)

    @property
    def paths(self) -> list[str]:
        """The path, or both paths of a renamed file."""
        return list(dict.fromkeys(path for path in (self.old, self.new) if path))

    @property
    def path(self) -> str:
        return self.new or self.old

    def lines(self, sign: str) -> Iterator[DiffLine]:
        return (line for hunk in self.hunks for line in hunk.lines if line.sign == sign)


_HUNK = re.compile(r"^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@ ?(.*)$", re.DOTALL)


def parse_diff(diff: str) -> list[DiffFile]:
    """The files of a git diff.

    A hunk's lines are counted, so a removed "-- x" (shown as "--- x") stays content. Lines end
    at a newline only: str.splitlines would also split the content at a form feed.
    """
    files: list[DiffFile] = []
    old_left = new_left = old_number = new_number = 0
    for raw in diff.split("\n"):
        if (old_left > 0 or new_left > 0) and raw[:1] in ("+", "-", " ", ""):
            sign = raw[:1] or " "
            number = old_number if sign == "-" else new_number
            files[-1].hunks[-1].lines.append(DiffLine(sign, number, raw[1:]))
            if sign != "+":
                old_left, old_number = old_left - 1, old_number + 1
            if sign != "-":
                new_left, new_number = new_left - 1, new_number + 1
        elif raw.startswith("\\"):  # "\ No newline at end of file"
            continue
        elif raw.startswith("diff --git "):
            path = _header_path(raw.removeprefix("diff --git "))
            files.append(DiffFile(old=path, new=path))
            old_left = new_left = 0
        elif files and (match := _HUNK.match(raw)):
            old_number, new_number = int(match[1]), int(match[3])
            old_left, new_left = int(match[2] or 1), int(match[4] or 1)
            files[-1].hunks.append(DiffHunk(heading=match[5], start=new_number))
        elif files:
            _read_header(files[-1], raw)
    return files


def _read_header(file: DiffFile, raw: str) -> None:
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


def code_of(text: str) -> str:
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
