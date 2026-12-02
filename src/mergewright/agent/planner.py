"""The Planner's plan and the scope check (Phase 2, step 19).

The Planner (an LLM) submits its plan as the arguments of the submit_plan tool, so the Plan model
checks it like any other tool call. The scope check is code: a plan that is too big for a run
without a human ends the run as PLAN_ONLY.
"""

from __future__ import annotations

import hashlib
import json
import posixpath
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from mergewright.config import Limits

Scope = Literal["local", "architectural"]
_Text = Annotated[str, Field(min_length=1)]


class Plan(BaseModel):
    """What the Planner wants changed, and why. The descriptions are shown to the model."""

    # As in tools.ToolArgs, an unknown field is an error. tools/registry.py imports this module,
    # so Plan cannot use ToolArgs.
    model_config = ConfigDict(extra="forbid")

    files: list[_Text] = Field(
        min_length=1,
        max_length=20,
        description="The files to change, relative to the repository root",
    )
    symbols: list[str] = Field(description="The functions and classes to change")
    root_cause: _Text = Field(description="Why the bug happens")
    change: _Text = Field(description="The change that fixes it")
    acceptance: list[str] = Field(description="What must be true when the bug is fixed")
    scope: Scope = Field(
        description="local: a small fix in existing code. architectural: a redesign"
    )
    public_api_change: bool = Field(
        description="True if the fix changes the repository's public API"
    )
    new_module: bool = Field(description="True if the fix adds a new module")


def scope_check(plan: Plan, limits: Limits) -> Scope:
    """Architectural if the Planner says so, or if the plan breaks one of the limits for a run."""
    return "architectural" if scope_reasons(plan, limits) else "local"


def scope_reasons(plan: Plan, limits: Limits) -> list[str]:
    """Why the plan is architectural, one reason per rule it breaks; empty for a local plan."""
    files = len(set(plan.files))
    rules = [
        (plan.scope == "architectural", "the Planner says the fix is architectural"),
        (plan.public_api_change, "the fix changes the public API"),
        (plan.new_module, "the fix adds a new module"),
        (files > limits.max_plan_files, f"{files} files, more than {limits.max_plan_files}"),
    ]
    return [reason for broken, reason in rules if broken]


def plan_hash(plan: dict[str, Any]) -> str:
    """One hash per (files, change). Two plans with the same hash ask for the same fix (D11)."""
    same = [sorted(plan_paths(plan["files"])), " ".join(plan["change"].split()).lower()]
    return hashlib.sha256(json.dumps(same).encode()).hexdigest()


def plan_paths(files: list[str]) -> set[str]:
    """The files as a git diff writes them: "./pkg/a.py" is "pkg/a.py"."""
    return {posixpath.normpath(path) for path in files}
