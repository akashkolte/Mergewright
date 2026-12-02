"""The plan's schema, the submit_plan tool and the scope check (planner.py)."""

import json
from pathlib import Path
from typing import Any

import pytest
from pydantic import ValidationError

from mergewright.agent.planner import Plan, scope_check
from mergewright.agent.tools import (
    CODER_TOOLS,
    PLANNER_TOOLS,
    TESTER_TOOLS,
    TOOLS,
    Workspace,
    execute,
)
from mergewright.config import Limits


def plan_args(**changes: Any) -> dict[str, Any]:
    return {
        "files": ["src/pkg/core.py"],
        "symbols": ["parse"],
        "root_cause": "parse drops the last token",
        "change": "read to the end of the text",
        "acceptance": ["parse('a b') returns both tokens"],
        "scope": "local",
        "public_api_change": False,
        "new_module": False,
        **changes,
    }


def paths(count: int) -> list[str]:
    return [f"src/pkg/m{i}.py" for i in range(count)]


# --- Schema --------------------------------------------------------------------------------


@pytest.mark.parametrize("changes", [{}, {"files": paths(20)}, {"symbols": [], "acceptance": []}])
def test_a_complete_plan_is_accepted(changes: dict[str, Any]):
    args = plan_args(**changes)

    assert Plan.model_validate(args).model_dump() == args


@pytest.mark.parametrize(
    "changes",
    [
        {"files": []},
        {"files": paths(21)},
        {"files": [""]},
        {"root_cause": ""},
        {"change": ""},
        {"scope": "huge"},
        {"new_module": None},
        {"risk": "low"},  # a field the plan does not have
    ],
)
def test_a_wrong_field_is_rejected(changes: dict[str, Any]):
    with pytest.raises(ValidationError) as error:
        Plan.model_validate(plan_args(**changes))

    assert error.value.errors()[0]["loc"][0] == next(iter(changes))


@pytest.mark.parametrize("field", plan_args())
def test_every_field_is_required(field: str):
    args = plan_args()
    del args[field]

    with pytest.raises(ValidationError, match=field):
        Plan.model_validate(args)


# --- The submit_plan tool ------------------------------------------------------------------


def test_submit_plan_accepts_a_valid_plan(tmp_path: Path):
    raw = json.dumps(plan_args())

    assert execute("submit_plan", raw, Workspace(tmp_path), PLANNER_TOOLS).ok


def test_submit_plan_returns_the_schema_error_to_the_planner(tmp_path: Path):
    raw = json.dumps(plan_args(scope="huge"))

    result = execute("submit_plan", raw, Workspace(tmp_path), PLANNER_TOOLS)

    assert not result.ok
    assert "scope" in result.output and "architectural" in result.output


def test_the_planner_can_only_read_and_submit():
    assert PLANNER_TOOLS == ("read_file", "search_code", "submit_plan")
    assert "submit_plan" not in (*CODER_TOOLS, *TESTER_TOOLS)
    schema = TOOLS["submit_plan"].schema()["function"]["parameters"]
    assert set(schema["required"]) == set(plan_args())


# --- Scope check ---------------------------------------------------------------------------

LIMITS = Limits(max_plan_files=2)


@pytest.mark.parametrize(
    ("changes", "scope"),
    [
        ({}, "local"),
        ({"files": paths(2)}, "local"),  # at the limit
        ({"files": paths(3)}, "architectural"),
        ({"files": ["a.py", "b.py", "a.py"]}, "local"),  # a file named twice counts once
        ({"scope": "architectural"}, "architectural"),
        ({"public_api_change": True}, "architectural"),
        ({"new_module": True}, "architectural"),
    ],
)
def test_scope_check(changes: dict[str, Any], scope: str):
    assert scope_check(Plan.model_validate(plan_args(**changes)), LIMITS) == scope


def test_the_limit_is_the_one_taken_from_the_dev_gold_patches():
    assert Limits().max_plan_files == 4  # phase-2.html, step 19
