"""The agent's tools and the registry that validates and runs them.

The Coder's file tools work on the host workspace, which is bind-mounted into the sandbox.
Paths from the model are untrusted: they are resolved and must stay inside the workspace. Tool
failures are returned as results, never raised to the graph, so a bad tool call cannot crash a
run. run_tests runs the test command inside the sandbox, never on the host: the Validator runs
the whole suite, and the Coder runs chosen existing tests while it works.
"""

from mergewright.agent.tools.base import ToolResult
from mergewright.agent.tools.registry import (
    BT_CODER_TOOLS,
    BTP_CODER_TOOLS,
    CODER_TOOLS,
    PLANNER_TOOLS,
    S0_CODER_TOOLS,
    TESTER_TOOLS,
    TOOLS,
    PlanWrongArgs,
    ToolSpec,
    execute,
)
from mergewright.agent.tools.run_tests import run_tests_for_coder
from mergewright.agent.tools.workspace import (
    DENIED_EDIT_FILES,
    MAX_READ_BYTES,
    MAX_SEARCH_HITS,
    MAX_SEARCH_LINE_CHARS,
    REPRO_TEST_FILE,
    ToolError,
    Workspace,
    edit_denied,
    edit_file,
    read_file,
    search_code,
    write_repro_test,
)

__all__ = [
    "BTP_CODER_TOOLS",
    "BT_CODER_TOOLS",
    "CODER_TOOLS",
    "DENIED_EDIT_FILES",
    "MAX_READ_BYTES",
    "MAX_SEARCH_HITS",
    "MAX_SEARCH_LINE_CHARS",
    "PLANNER_TOOLS",
    "REPRO_TEST_FILE",
    "S0_CODER_TOOLS",
    "TESTER_TOOLS",
    "TOOLS",
    "PlanWrongArgs",
    "ToolError",
    "ToolResult",
    "ToolSpec",
    "Workspace",
    "edit_denied",
    "edit_file",
    "execute",
    "read_file",
    "run_tests_for_coder",
    "search_code",
    "write_repro_test",
]
