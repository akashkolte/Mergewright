"""The attempt ledger and the loop guards' facts (D11, P2-L in docs/plans/phase-2-prs.md).

A run must not spend its budget repeating what already failed. Code, never an LLM, records each
rejected attempt and recognizes a repeat. The nodes that use this are in pipeline/ledger.py
(base_l). The state keeps only hashes and counts; the ledger itself is in the run log.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import asdict, dataclass
from typing import Any

from mergewright.agent.repro import diff_sections
from mergewright.agent.runlog import RunLog

_MAX_LISTED = 10  # failing tests and files shown per attempt
_MAX_NOTE_CHARS = 200
_HEADER = "Attempts so far; do not repeat these (newest first):"
_CUT = "\n[cut to fit]"


@dataclass(frozen=True)
class Attempt:
    """One rejected attempt. Every field is a fact recorded by code, except coder_note."""

    number: int
    files: list[str]
    diff_hash: str
    failing_tests: list[str]
    reason: str
    coder_note: str  # the Coder's own explanation: a claim, shown as one
    plan_hash: str = ""  # the plan it followed; "" for a system with no Planner


def record_attempt(log: RunLog, attempt: Attempt) -> None:
    log.event("attempt", **asdict(attempt))


def recorded_attempts(log: RunLog) -> list[Attempt]:
    """The run's rejected attempts, oldest first, as the run log has them (canary redacted)."""
    names = Attempt.__dataclass_fields__
    return [
        Attempt(**{name: event[name] for name in names})
        for event in log.events()
        if event["event"] == "attempt"
    ]


def ledger_message(attempts: list[Attempt], max_chars: int) -> str:
    """The block the Coder sees on a retry, newest attempt first; "" with no attempts."""
    if not attempts:
        return ""
    text = "\n".join([_HEADER, *(_entry(attempt) for attempt in reversed(attempts))])
    return text if len(text) <= max_chars else text[: max_chars - len(_CUT)] + _CUT


def _entry(attempt: Attempt) -> str:
    return (
        f"- Attempt {attempt.number}: rejected, {attempt.reason}. "
        f"Files changed: {_listed(attempt.files)}. "
        f"Failing tests: {_listed(attempt.failing_tests)}.\n"
        f"  The Coder's claim (not checked): {_one_line(attempt.coder_note)}"
    )


def _listed(names: list[str]) -> str:
    more = len(names) - _MAX_LISTED
    shown = ", ".join(names[:_MAX_LISTED]) or "none"
    return f"{shown} and {more} more" if more > 0 else shown


def _one_line(note: str) -> str:
    line = " ".join(note.split()) or "none"
    return line if len(line) <= _MAX_NOTE_CHARS else line[:_MAX_NOTE_CHARS] + "..."


def coder_note(assistant: dict[str, Any]) -> str:
    """The Coder's explanation in the message that ended its turn: finish's summary, or its text."""
    for call in assistant.get("tool_calls", []):
        if call["function"]["name"] == "finish":
            args = _parsed(call["function"]["arguments"])
            if isinstance(args, dict) and args.get("summary"):
                return str(args["summary"])
    return assistant.get("content") or ""


def source_changes(diff: str) -> tuple[list[str], str]:
    """(files, hash) of the changes to the repository's own files in a diff of the workspace."""
    changed = _changed_sections(diff)
    digest = hashlib.sha256("".join(part for _, part in changed).encode()).hexdigest()
    return [path for path, _ in changed], digest


def source_diff(diff: str) -> str:
    """The part of a workspace diff that changes the repository's own files."""
    return "".join(part for _, part in _changed_sections(diff))


def new_files_diff(diff: str) -> str:
    """The part of a workspace diff that adds files: what source_diff leaves out."""
    return "".join(part for _, part in diff_sections(diff) if _is_new_file(part))


def _changed_sections(diff: str) -> list[tuple[str, str]]:
    """The diff's (path, section) pairs, without the new files.

    The Coder's edit_file cannot create a file, so new files are the Tester's test and leftovers
    of test runs (for example __pycache__). They would make two identical fixes look different.
    """
    return [(path, part) for path, part in diff_sections(diff) if not _is_new_file(part)]


def _is_new_file(section: str) -> bool:
    """The mode line comes right after the "diff --git" line, before any file content."""
    return "\n" in section and section.split("\n", 2)[1].startswith("new file mode ")


def call_key(name: str, arguments: str) -> str:
    """One key per (tool, arguments). The order of the arguments does not matter."""
    parsed = _parsed(arguments)
    args = arguments if parsed is None else json.dumps(parsed, sort_keys=True)
    return f"{name}:{hashlib.sha256(args.encode()).hexdigest()}"


def _parsed(arguments: str) -> Any:
    """The arguments as JSON; {} when empty, None when the model sent invalid JSON."""
    try:
        return json.loads(arguments or "{}")
    except json.JSONDecodeError:
        return None
