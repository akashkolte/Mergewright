"""Deterministic checks on a patch: the diff rules and the lint delta (Phase 2, step 20).

check_diff is a pure function over the diff's text. lint_delta runs the repository's own lint and
type tools in the sandbox.

The tamper detector (spec Section 4.4) looks for a patch that makes the tests pass without a fix.
It sees only the changed lines and reads them as text, so it is a guard against the known ways
to do that, not a proof that there is none.
"""

from mergewright.agent.checks.diff_checks import check_diff, check_workspace
from mergewright.agent.checks.findings import Finding
from mergewright.agent.checks.lint_delta import LINT_MARKER, changed_lines, lint_delta

__all__ = [
    "LINT_MARKER",
    "Finding",
    "changed_lines",
    "check_diff",
    "check_workspace",
    "lint_delta",
]
