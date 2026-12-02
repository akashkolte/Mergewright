"""Finding: one problem a patch check reports, and the rule names the tamper detector uses."""

from __future__ import annotations

from dataclasses import dataclass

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
