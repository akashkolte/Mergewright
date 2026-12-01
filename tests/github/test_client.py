import httpx
import pytest

from mergewright.github.client import (
    AWAITING_APPROVAL,
    COMMENT_LIMIT,
    GitHub,
    GitHubError,
    marker,
    status_body,
)
from tests.fakes import FakeGitHub

REPO = "octo/demo"


def make(fake: FakeGitHub) -> GitHub:
    return GitHub("tok-secret", http=fake.client(), api=FakeGitHub.API)


def test_post_comment_creates_once_then_edits_the_same_comment_across_pages():
    fake = FakeGitHub(page_size=1)  # the marker comment ends up on page 2
    fake.comments[1] = {"id": 1, "issue": 7, "body": "someone else's comment", "user": {"id": 2}}
    github = make(fake)

    first = github.post_comment(REPO, 7, "r1", status_body("r1", "RUNNING", "working"))
    second = github.post_comment(REPO, 7, "r1", status_body("r1", "DONE", "finished"))

    assert first == second
    run_comments = [c for c in fake.issue_comments(7) if marker("r1") in c["body"]]
    assert len(run_comments) == 1 and "DONE" in run_comments[0]["body"]
    assert all(r.headers["Authorization"] == "Bearer tok-secret" for r in fake.requests)


def test_post_comment_never_reuses_another_users_comment_that_copies_the_marker():
    fake = FakeGitHub()
    fake.comments[1] = {"id": 1, "issue": 7, "body": f"{marker('r1')} mine", "user": {"id": 2}}
    fake.comments[2] = {"id": 2, "issue": 7, "body": marker("r1"), "user": None}  # deleted account
    github = make(fake)

    posted = github.post_comment(REPO, 7, "r1", status_body("r1", "RUNNING", "working"))
    edited = github.post_comment(REPO, 7, "r1", status_body("r1", "DONE", "finished"))

    assert posted == edited and posted not in (1, 2)
    assert fake.comments[1]["body"] == f"{marker('r1')} mine"
    assert fake.comments[2]["body"] == marker("r1")


def test_open_pr_reuses_the_open_pr_of_the_run():
    fake = FakeGitHub()
    github = make(fake)

    first = github.open_pr(REPO, "r1", "main", "Mergewright: fix", "Fixes #7")
    second = github.open_pr(REPO, "r1", "main", "Mergewright: fix", "Fixes #7")

    assert first == second == (1, "https://github.test/pull/1")
    assert len(fake.pulls) == 1
    assert fake.pulls[0]["head"] == "mergewright/r1" and marker("r1") in fake.pulls[0]["body"]


def test_permission_reads_the_base_level_not_a_custom_role_and_404_is_none():
    github = make(FakeGitHub(permissions={"alice": "write"}))

    assert github.permission(REPO, "alice") == "write"
    assert github.permission(REPO, "mallory") == "none"


def test_an_api_error_names_the_status_but_never_the_token():
    def deny(request: httpx.Request) -> httpx.Response:
        return httpx.Response(403, json={"message": "Resource not accessible"})

    github = GitHub("tok-secret", http=httpx.Client(transport=httpx.MockTransport(deny)))

    with pytest.raises(GitHubError, match="HTTP 403") as caught:
        github.permission(REPO, "alice")
    assert "tok-secret" not in str(caught.value)


def test_status_body_escapes_mentions_and_keeps_the_diff_in_an_unbreakable_fence():
    diff = "+x = '```'\n+# @someone\n"

    body = status_body("r1", AWAITING_APPROVAL, "ping @owner", diff)

    assert body.startswith(marker("r1"))
    assert "@​owner" in body and "@owner" not in body
    assert "````diff\n" + diff + "````" in body  # a 4-backtick fence around a 3-backtick run
    assert "/approve" in body and "/reject <reason>" in body
    assert "/approve" not in status_body("r1", "DONE", "x")
    assert len(status_body("r1", AWAITING_APPROVAL, "", "+" * COMMENT_LIMIT)) > COMMENT_LIMIT
