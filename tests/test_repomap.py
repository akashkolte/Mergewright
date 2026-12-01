"""The repo map (repomap.py), on small repos under tmp_path."""

from pathlib import Path

import pytest

from mergewright.repomap import repo_map

CORE = """\
import os


class Parser:
    def method(self):  # a method: not top-level, so not listed
        pass


def parse(text):
    return text


async def fetch():
    pass
"""


def make_repo(root: Path, files: dict[str, str]) -> Path:
    for path, text in files.items():
        (root / path).parent.mkdir(parents=True, exist_ok=True)
        (root / path).write_text(text)
    return root


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    return make_repo(
        tmp_path,
        {
            "pyproject.toml": "[project]\n",
            "README.md": "# demo\n",
            "src/pkg/core.py": CORE,
            "src/pkg/broken.py": "def oops(:\n",
            "src/pkg/data.json": "{}",  # not Python and not at the top: left out
            "tests/test_core.py": "def test_parse():\n    pass\n",
            "tests/conftest.py": "import pytest\n",
            ".venv/lib/site.py": "def hidden():\n    pass\n",  # a skipped folder
        },
    )


def test_the_map_lists_files_and_the_symbols_of_code_files(repo: Path):
    assert repo_map(repo, 8_000).splitlines() == [
        "README.md",  # every file at the top of the repo
        "pyproject.toml",
        "src/pkg/broken.py",  # does not parse: listed without symbols
        "src/pkg/core.py: class Parser (4), def parse (9), async def fetch (13)",
        "tests/conftest.py",  # tests are listed without symbols
        "tests/test_core.py",
    ]


def test_symlinks_are_not_followed(repo: Path, tmp_path_factory: pytest.TempPathFactory):
    outside = tmp_path_factory.mktemp("outside")
    (outside / "secret.py").write_text("def secret():\n    pass\n")
    (repo / "linked").symlink_to(outside)
    (repo / "link.py").symlink_to(outside / "secret.py")

    assert "secret" not in repo_map(repo, 8_000)


def test_a_long_map_drops_the_symbols_first(tmp_path: Path):
    many = "".join(f"def function_{i}():\n    pass\n" for i in range(50))
    repo = make_repo(tmp_path, {"pkg/big.py": many, "pkg/small.py": "def one():\n    pass\n"})
    full = repo_map(repo, 8_000)

    shorter = repo_map(repo, max_chars=len(full) - 1)

    assert shorter.splitlines()[1:] == ["pkg/big.py", "pkg/small.py"]  # files, no symbols
    assert shorter.startswith("(classes and functions left out")


def test_a_very_long_map_is_cut_and_says_what_is_missing(tmp_path: Path):
    files = {f"pkg/module_{i:03}.py": "x = 1\n" for i in range(200)}
    repo = make_repo(tmp_path, files)

    cut = repo_map(repo, max_chars=500)

    assert len(cut) <= 500
    lines = cut.splitlines()
    shown = len(lines) - 2  # minus the note at the top and the line at the end
    assert lines[1] == "pkg/module_000.py"
    assert lines[-1] == f"... and {200 - shown} more files not shown; use search_code to find them"
