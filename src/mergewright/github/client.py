"""GitHub REST client and the only two GitHub writers: post_comment and open_pr.

Both writers are effectively-once (spec Section 7): every write is preceded by a lookup of the
run marker `<!-- mergewright-run: <run-id> -->`, and a match is reused, so a retry never makes
a second comment or a second PR. They are plain methods with no server or Temporal imports, so
they can later become Temporal activities unchanged. The token is sent only in the
Authorization header and never appears in an error message.
"""

from __future__ import annotations

import re

import httpx

API = "https://api.github.com"
MARKER_PREFIX = "<!-- mergewright-run:"
# GitHub rejects comment bodies over 65,536 characters; keep a margin for the status text.
COMMENT_LIMIT = 65_000
WRITE_PERMISSIONS = frozenset({"admin", "write"})  # base levels: maintain reads as write
AWAITING_APPROVAL = "AWAITING_APPROVAL"


class GitHubError(Exception):
    """A GitHub API call failed. The message never holds the token."""


def marker(run_id: str) -> str:
    return f"{MARKER_PREFIX} {run_id} -->"


def branch_name(run_id: str) -> str:
    return f"mergewright/{run_id}"


def escape_mentions(text: str) -> str:
    """Put a zero-width space after each `@`, so generated text never notifies anyone."""
    return text.replace("@", "@​")


def _fence(text: str) -> str:
    """A backtick fence longer than any backtick run in text, so text cannot close it."""
    longest = max((len(run) for run in re.findall(r"`+", text)), default=0)
    return "`" * max(3, longest + 1)


def status_body(
    run_id: str, status: str, reason: str, diff: str = "", pr_url: str | None = None
) -> str:
    """The run's status comment in Markdown. The diff sits in a fence it cannot break out of,
    where GitHub renders no mentions; everything else generated is mention-escaped. The caller
    checks the length against COMMENT_LIMIT."""
    lines = [marker(run_id), f"**Mergewright run `{run_id}`: {status}**", ""]
    if reason:
        lines += [escape_mentions(reason), ""]
    if pr_url:
        lines += [f"Pull request: {pr_url}", ""]
    if diff:
        fence = _fence(diff)
        lines += [f"{fence}diff", diff.rstrip("\n"), fence, ""]
    if status == AWAITING_APPROVAL:
        lines.append(
            "Reply `/approve` to push branch `"
            + branch_name(run_id)
            + "` and open a pull request, or `/reject <reason>`."
        )
    return "\n".join(lines).rstrip("\n") + "\n"


class GitHub:
    def __init__(self, token: str, http: httpx.Client | None = None, api: str = API) -> None:
        self._http = http or httpx.Client(timeout=30.0)
        self._api = api.rstrip("/")
        self._user_id: int | None = None  # the token's account, read once
        self._headers = {
            "Authorization": f"Bearer {token}",
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
        }

    def _request(self, method: str, url: str, ok_404: bool = False, **kwargs) -> httpx.Response:
        if url.startswith("/"):
            url = self._api + url
        try:
            response = self._http.request(method, url, headers=self._headers, **kwargs)
        except httpx.HTTPError as exc:
            raise GitHubError(f"{method} {url.split('?')[0]}: {type(exc).__name__}") from exc
        if response.is_success or (ok_404 and response.status_code == 404):
            return response
        try:
            detail = response.json().get("message", "")
        except ValueError:
            detail = ""
        raise GitHubError(f"{method} {url.split('?')[0]}: HTTP {response.status_code} {detail}")

    def _pages(self, path: str, params: dict) -> list[dict]:
        """Every item of a list endpoint, following the Link header's next pages."""
        items: list[dict] = []
        response = self._request("GET", path, params={**params, "per_page": 100})
        while True:
            items += response.json()
            next_url = response.links.get("next", {}).get("url")
            if not next_url:
                return items
            response = self._request("GET", next_url)

    def post_comment(self, repo: str, issue: int, run_id: str, body: str) -> int:
        """Create or edit the run's one status comment on the issue; return its id.

        Only a comment by the token's own account is edited: the marker is public, so anyone
        can copy it into a comment that they can still change.
        """
        tag = marker(run_id)
        if tag not in body:
            body = f"{tag}\n{body}"
        comments = self._pages(f"/repos/{repo}/issues/{issue}/comments", {})
        for comment in comments:
            author = (comment.get("user") or {}).get("id")  # no user: a deleted account
            if tag in (comment.get("body") or "") and author == self._own_id():
                path = f"/repos/{repo}/issues/comments/{comment['id']}"
                self._request("PATCH", path, json={"body": body})
                return comment["id"]
        created = self._request(
            "POST", f"/repos/{repo}/issues/{issue}/comments", json={"body": body}
        )
        return created.json()["id"]

    def _own_id(self) -> int:
        if self._user_id is None:
            self._user_id = self._request("GET", "/user").json()["id"]
        return self._user_id

    def open_pr(self, repo: str, run_id: str, base: str, title: str, body: str) -> tuple[int, str]:
        """Open the run's draft PR from branch mergewright/<run-id>, or reuse it; return number,
        URL. Always a draft (spec Section 7): a human reviews it and marks it ready."""
        tag = marker(run_id)
        if tag not in body:
            body = f"{body}\n\n{tag}"
        owner = repo.split("/")[0]
        head = branch_name(run_id)
        params = {"head": f"{owner}:{head}", "state": "open"}
        for pr in self._pages(f"/repos/{repo}/pulls", params):
            if tag in (pr.get("body") or ""):
                return pr["number"], pr["html_url"]
        payload = {"title": title, "head": head, "base": base, "body": body, "draft": True}
        pr = self._request("POST", f"/repos/{repo}/pulls", json=payload).json()
        return pr["number"], pr["html_url"]

    def permission(self, repo: str, user: str) -> str:
        """The user's base permission on the repo: admin, write, read or none. GitHub reports
        maintain as write and triage as read. Not role_name: a custom role has any name."""
        path = f"/repos/{repo}/collaborators/{user}/permission"
        response = self._request("GET", path, ok_404=True)
        if response.status_code == 404:
            return "none"
        return response.json().get("permission") or "none"
