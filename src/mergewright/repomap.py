"""The repo map: a short text overview of a repository, for an agent to find its way.

It lists the Python files and, for each file that is not a test, its top-level classes and
functions with their line numbers. Code builds it from the files (Python's ast module); no LLM
is involved. The Tester reads it first (Phase 2, step 18), and later the Planner (step 19).

Example:

    pyproject.toml
    src/pkg/core.py: class Parser (12), def parse (40)
    tests/test_core.py
"""

from __future__ import annotations

import ast
import os
from pathlib import Path

from mergewright.testing import SKIP_DIRS

MAX_MAP_CHARS = 8_000  # about 2,000 tokens: enough to orient, small next to the model's context

_NO_SYMBOLS = "(classes and functions left out: the map is too long; use search_code to find them)"
_MORE_FILES = "... and {} more files not shown; use search_code to find them"


def repo_map(root: Path, max_chars: int = MAX_MAP_CHARS) -> str:
    """The map of the repository at root, at most max_chars long.

    When the full map is too long, it tries again without the symbols (files only). When even
    that is too long, it cuts the file list and says how many files were left out.
    """
    files = _listed_files(root)
    full = "\n".join(_describe(root, path) for path in files)
    if len(full) <= max_chars:
        return full
    names = "\n".join([_NO_SYMBOLS, *files])
    if len(names) <= max_chars:
        return names
    return _cut(files, max_chars)


def _listed_files(root: Path) -> list[str]:
    """Every file at the top of the repo, and every .py file below it, sorted by path."""
    found: list[str] = []
    for dirpath, dirnames, filenames in os.walk(root):  # does not follow symlinked folders
        dirnames[:] = sorted(d for d in dirnames if d not in SKIP_DIRS)
        folder = Path(dirpath)
        for name in sorted(filenames):
            path = folder / name
            if path.is_symlink():
                continue  # it may point outside the repo
            if folder == root or name.endswith(".py"):
                found.append(path.relative_to(root).as_posix())
    return sorted(found)


def _describe(root: Path, path: str) -> str:
    """One line of the map: the path, plus the symbols of a Python file that is not a test."""
    name = Path(path).name
    is_test = name.startswith("test_") or name.endswith("_test.py") or name == "conftest.py"
    if not name.endswith(".py") or is_test:
        return path
    symbols = _top_level_symbols(root / path)
    return f"{path}: {', '.join(symbols)}" if symbols else path


def _top_level_symbols(file: Path) -> list[str]:
    """The top-level classes and functions of a Python file, for example "class Parser (12)".

    A file that cannot be read or parsed gives an empty list, so it is listed without symbols.
    """
    try:
        tree = ast.parse(file.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, SyntaxError, ValueError):
        return []
    kinds = {ast.ClassDef: "class", ast.FunctionDef: "def", ast.AsyncFunctionDef: "async def"}
    return [
        f"{kinds[type(node)]} {node.name} ({node.lineno})"
        for node in tree.body
        if type(node) in kinds
    ]


def _cut(files: list[str], max_chars: int) -> str:
    """The note, the first files that fit in max_chars, and how many files are missing."""
    room = max_chars - len(_MORE_FILES) - 10  # keep room for the closing line and its number
    kept = [_NO_SYMBOLS]
    size = len(_NO_SYMBOLS)
    for path in files:
        if size + 1 + len(path) > room:
            break
        kept.append(path)
        size += 1 + len(path)
    shown = len(kept) - 1  # the note is not a file
    return "\n".join([*kept, _MORE_FILES.format(len(files) - shown)])
