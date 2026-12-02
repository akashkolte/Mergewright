"""The tool registry: argument models, the control tools, the ToolSpec table and execute.

Tool failures are returned as results, never raised to the graph, so a bad tool call cannot
crash a run. The tools that run tests are in run_tests.py: they need the sandbox.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from pydantic import BaseModel, Field, ValidationError

from mergewright.agent.planner import Plan
from mergewright.agent.tools.base import ToolArgs, ToolResult, invalid_args
from mergewright.agent.tools.run_tests import RunTestsArgs
from mergewright.agent.tools.workspace import (
    REPRO_TEST_FILE,
    ToolError,
    Workspace,
    edit_file,
    read_file,
    search_code,
    write_repro_test,
)


class ReadFileArgs(ToolArgs):
    path: str = Field(description="File path relative to the repository root")
    start: int | None = Field(default=None, description="First line (1-based)")
    end: int | None = Field(default=None, description="Last line (inclusive)")


class SearchCodeArgs(ToolArgs):
    pattern: str = Field(description="Python regular expression to search for")
    glob: str = Field(
        default="*.py",
        description="File name pattern, for example *.py, or path pattern relative to the "
        "repository root, for example tests/*.py",
    )
    path: str | None = Field(
        default=None,
        description="File or folder to search, relative to the repository root (default: all)",
    )


class EditFileArgs(ToolArgs):
    path: str = Field(description="File path relative to the repository root")
    old: str = Field(description="Exact text to replace; must occur exactly once")
    new: str = Field(description="Replacement text")


class WriteReproTestArgs(ToolArgs):
    path: str = Field(
        description=f"Where to write {REPRO_TEST_FILE}, relative to the repository root, in a "
        f"folder that already holds tests, for example tests/{REPRO_TEST_FILE}"
    )
    content: str = Field(
        description="The whole file: pytest tests that fail now, because of the bug"
    )


class FinishArgs(ToolArgs):
    summary: str = Field(default="", description="One paragraph: the cause and your change")


def finish(ws: Workspace, summary: str = "") -> str:
    """End the Coder's turn. The graph routes to the Validator; this only acknowledges the call."""
    return "finished; the test suite runs now"


class SubmitTestArgs(ToolArgs):
    summary: str = Field(default="", description="One sentence: what your test checks")


def submit_test(ws: Workspace, summary: str = "") -> str:
    """End the Tester's turn. The graph then runs the reproduction check on the test file."""
    return "submitted; the reproduction check runs now"


def submit_plan(ws: Workspace, **plan: Any) -> str:
    """End the Planner's turn. Plan has checked the fields; the graph then runs the scope check."""
    return "submitted; the scope check runs now"


class DisputeTestArgs(ToolArgs):
    reason: str = Field(description="Why the reproduction test itself is wrong, with evidence")


def dispute_test(ws: Workspace, reason: str) -> str:
    """The Coder says the Tester's test is wrong. The b_t graph ends the run (TEST_DISPUTED)."""
    return "dispute recorded; the run ends"


class PlanWrongArgs(ToolArgs):
    reason: str = Field(description="Why the plan cannot fix the bug, with evidence from the code")


def plan_wrong(ws: Workspace, reason: str) -> str:
    """The Coder says the plan is wrong. The b_tp graph sends the run back to the Planner, once."""
    return "recorded; the Planner plans again"


@dataclass(frozen=True)
class ToolSpec:
    name: str
    description: str
    args_model: type[BaseModel]
    run: Callable[..., Any] | None  # None: needs the sandbox, so the graph runs it

    def schema(self) -> dict[str, Any]:
        """OpenAI-style function schema for the chat completions `tools` parameter."""
        params = self.args_model.model_json_schema()
        params.pop("title", None)
        return {
            "type": "function",
            "function": {"name": self.name, "description": self.description, "parameters": params},
        }


TOOLS: dict[str, ToolSpec] = {
    spec.name: spec
    for spec in (
        ToolSpec("read_file", "Read lines of a file, with line numbers.", ReadFileArgs, read_file),
        ToolSpec(
            "search_code",
            "Search the repository for lines matching a regular expression.",
            SearchCodeArgs,
            search_code,
        ),
        ToolSpec(
            "edit_file",
            "Replace one exact occurrence of old text with new text in a file.",
            EditFileArgs,
            edit_file,
        ),
        ToolSpec(
            "write_repro_test",
            f"Create or overwrite your reproduction test file. Only {REPRO_TEST_FILE}, in a "
            "folder that already holds the repository's tests.",
            WriteReproTestArgs,
            write_repro_test,
        ),
        ToolSpec(
            "run_tests",
            "Run existing tests (chosen files or node ids, or the whole suite) on your change "
            "and get the pass/fail counts, the failing ids and the output tail.",
            RunTestsArgs,
            None,  # runs in the sandbox: the graph calls run_tests_for_coder
        ),
        ToolSpec(
            "submit_test",
            "Call when your test file is ready: every test in it fails now, because of the "
            "bug. The test file is then run 3 times on the current code to check it.",
            SubmitTestArgs,
            submit_test,
        ),
        ToolSpec(
            "submit_plan",
            "Call when your plan is ready. The scope check then decides if the run may fix the "
            "bug, or if the fix is too big and only the plan is reported.",
            Plan,
            submit_plan,
        ),
        ToolSpec(
            "dispute_test",
            "Call only if you are sure the reproduction test itself is wrong, not your code. "
            "First change the code and run the reproduction test. The run then ends.",
            DisputeTestArgs,
            dispute_test,
        ),
        ToolSpec(
            "plan_wrong",
            "Call only if you are sure the plan cannot fix the bug. The Planner then plans again, "
            "once in a run, and the code goes back to its start.",
            PlanWrongArgs,
            plan_wrong,
        ),
        ToolSpec(
            "finish",
            "Call when the fix is complete. The repository's full test suite then runs as the "
            "final check; if tests fail, you get the failures.",
            FinishArgs,
            finish,
        ),
    )
}

CODER_TOOLS = ("read_file", "search_code", "edit_file", "run_tests", "finish")
# The Coder in b_t (Phase 2) may also say that the Tester's test is wrong.
BT_CODER_TOOLS = (*CODER_TOOLS, "dispute_test")
# The Coder in b_tp (step 19) may also say that the Planner's plan is wrong.
BTP_CODER_TOOLS = (*BT_CODER_TOOLS, "plan_wrong")
# The Coder in s0 (the ablation with no execution feedback) cannot run tests.
S0_CODER_TOOLS = tuple(name for name in CODER_TOOLS if name != "run_tests")
# The Tester writes its one test file but never edits the repository's code (Phase 2).
TESTER_TOOLS = ("read_file", "search_code", "run_tests", "write_repro_test", "submit_test")
# The Planner only reads, then submits its plan (Phase 2, step 19).
PLANNER_TOOLS = ("read_file", "search_code", "submit_plan")


def execute(name: str, raw_args: str, ws: Workspace, allowed: tuple[str, ...]) -> ToolResult:
    """Validate and run one tool call from the model. Every failure becomes an error result."""
    if name not in TOOLS:
        return ToolResult(False, f"unknown tool {name!r}; available: {', '.join(allowed)}")
    if name not in allowed:
        return ToolResult(False, f"tool {name!r} is not allowed for this agent")
    spec = TOOLS[name]
    if spec.run is None:
        return ToolResult(False, f"tool {name!r} runs in the sandbox, not on the workspace")
    try:
        args = spec.args_model.model_validate(json.loads(raw_args or "{}"))
    except (json.JSONDecodeError, ValidationError) as exc:
        return invalid_args(name, spec.args_model, exc)
    try:
        result = spec.run(ws, **args.model_dump())
    except ToolError as exc:
        return ToolResult(False, str(exc))
    if isinstance(result, list):
        return ToolResult(True, json.dumps(result))
    return ToolResult(True, str(result))
