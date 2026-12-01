import hashlib
import hmac

import pytest

from mergewright.github.client import marker
from mergewright.github.webhook import Decision, Trigger, parse_event, verify_signature

SECRET = b"s3cret"
REPO = {"full_name": "octo/demo", "default_branch": "trunk"}
ISSUE = {"number": 7, "title": "median is wrong", "body": "even lengths"}


def labeled(name: str = "mergewright") -> dict:
    return {"action": "labeled", "label": {"name": name}, "issue": ISSUE, "repository": REPO}


def comment(body: str, user_type: str = "User", **issue) -> dict:
    return {
        "action": "created",
        "issue": {**ISSUE, **issue},
        "comment": {"body": body, "user": {"login": "alice", "type": user_type}},
        "repository": REPO,
    }


def test_signature_valid_invalid_and_missing():
    body = b'{"a": 1}'
    good = "sha256=" + hmac.new(SECRET, body, hashlib.sha256).hexdigest()

    assert verify_signature(SECRET, body, good)
    assert not verify_signature(SECRET, body + b" ", good)
    assert not verify_signature(b"other", body, good)
    assert not verify_signature(SECRET, body, None)
    assert not verify_signature(SECRET, body, good.removeprefix("sha256="))


def test_the_mergewright_label_triggers_a_run_and_other_labels_do_not():
    assert parse_event("issues", labeled()) == Trigger(
        "octo/demo", 7, "median is wrong", "even lengths", "trunk"
    )
    assert parse_event("issues", labeled("bug")) is None
    assert parse_event("issues", {**labeled(), "action": "opened"}) is None


@pytest.mark.parametrize(
    "text, approve, reason",
    [("/approve", True, ""), ("/reject  too broad, see #3 \nmore", False, "too broad, see #3")],
)
def test_approve_and_reject_comments_are_decisions(text, approve, reason):
    assert parse_event("issue_comment", comment(text)) == Decision(
        "octo/demo", 7, "alice", approve, reason
    )


@pytest.mark.parametrize(
    "payload",
    [
        comment("/approve", user_type="Bot"),
        comment(f"{marker('r1')}\n/approve"),
        comment("/approve", pull_request={"url": "x"}),
        comment("please /approve"),
        comment("/approved"),
        {**comment("/approve"), "action": "edited"},
    ],
    ids=["bot", "own-comment", "pr-comment", "not-first", "other-word", "edited"],
)
def test_other_comments_are_ignored(payload):
    assert parse_event("issue_comment", payload) is None
