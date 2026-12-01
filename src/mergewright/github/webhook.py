"""GitHub webhook checks and parsing: pure functions, no I/O.

verify_signature checks the X-Hub-Signature-256 HMAC. parse_event turns a delivery into a
Trigger (the `mergewright` label was added to an issue) or a Decision (`/approve` or
`/reject <reason>` as the first line of a new issue comment), and ignores everything else.
The event text is untrusted data: only these two commands are read from it.
"""

from __future__ import annotations

import hashlib
import hmac
from dataclasses import dataclass

from mergewright.github.client import MARKER_PREFIX

LABEL = "mergewright"


@dataclass(frozen=True)
class Trigger:
    repo: str  # owner/name
    issue: int
    title: str
    body: str
    default_branch: str


@dataclass(frozen=True)
class Decision:
    repo: str
    issue: int
    user: str
    approve: bool
    reason: str


def verify_signature(secret: bytes, body: bytes, header: str | None) -> bool:
    if not header or not header.startswith("sha256="):
        return False
    expected = hmac.new(secret, body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, header.removeprefix("sha256="))


def parse_event(event: str, payload: dict) -> Trigger | Decision | None:
    try:
        repo = payload["repository"]["full_name"]
        issue = payload["issue"]
        number = int(issue["number"])
    except (KeyError, TypeError, ValueError):
        return None
    action = payload.get("action")
    if event == "issues" and action == "labeled":
        if (payload.get("label") or {}).get("name") != LABEL:
            return None
        return Trigger(
            repo=repo,
            issue=number,
            title=issue.get("title") or "",
            body=issue.get("body") or "",
            default_branch=payload["repository"].get("default_branch") or "main",
        )
    if event != "issue_comment" or action != "created" or "pull_request" in issue:
        return None
    comment = payload.get("comment") or {}
    user = comment.get("user") or {}
    text = comment.get("body") or ""
    if user.get("type") == "Bot" or MARKER_PREFIX in text:
        return None  # our own status comment, or another bot
    lines = text.strip().splitlines()
    command, _, rest = (lines[0].strip() if lines else "").partition(" ")
    if command not in ("/approve", "/reject"):
        return None
    return Decision(
        repo=repo,
        issue=number,
        user=user.get("login") or "",
        approve=command == "/approve",
        reason=rest.strip(),
    )
