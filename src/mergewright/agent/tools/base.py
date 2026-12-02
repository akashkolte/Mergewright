"""What every tool shares: the argument base class, the result type and the bad-argument error."""

from __future__ import annotations

from dataclasses import dataclass

from pydantic import BaseModel, ConfigDict


class ToolArgs(BaseModel):
    """The arguments of a tool. An unknown argument is an error: dropped, it changes the call.

    planner.Plan (submit_plan's arguments) cannot use this class, so it sets the same config.
    """

    model_config = ConfigDict(extra="forbid")


@dataclass
class ToolResult:
    ok: bool
    output: str


def invalid_args(name: str, model: type[BaseModel], exc: Exception) -> ToolResult:
    """The error for arguments that do not fit the tool. Pydantic does not list the valid ones."""
    valid = ", ".join(model.model_fields)
    return ToolResult(False, f"invalid arguments for {name}: {exc}\nThe valid arguments: {valid}")
