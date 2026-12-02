"""`mergewright graph`: print the workflow graph as Mermaid."""

from __future__ import annotations

from mergewright.agent.graph import (
    assemble_graph,
    next_after_coder,
    next_after_tools,
    next_after_validator,
)
from mergewright.cli.common import EXIT_DONE


def graph_command() -> int:
    # The graph's shape does not depend on the node bodies, so no-op nodes are enough to draw it.
    def noop(state):
        return {}

    graph = assemble_graph(
        coder=noop,
        tools=noop,
        validator=noop,
        after_coder=next_after_coder,
        after_tools=next_after_tools,
        after_validator=next_after_validator,
    )
    print(graph.compile().get_graph().draw_mermaid())
    return EXIT_DONE
