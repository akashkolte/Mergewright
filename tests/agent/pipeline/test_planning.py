"""The Planner node by node (pipeline/planning.py): scripted replies, no Docker, no model."""

import json
from pathlib import Path

from langgraph.graph import END

from mergewright.agent.graph import AgentDeps
from mergewright.agent.pipeline import (
    initial_planner_state,
    next_after_plan_check,
    next_after_planner,
    next_after_planner_tools,
    plan_check_step,
    planner_deps,
    planner_step,
    planner_tools_step,
    start_coder_with_plan_step,
    start_planner_step,
)
from mergewright.agent.runlog import RunLog
from mergewright.agent.tools import Workspace
from mergewright.config import Limits
from mergewright.llm import LLMResponse, ScriptedLLM
from mergewright.sandbox.canary import Canary
from tests.agent.pipeline.helpers import (
    COMMAND,
    NO_TOOL_CALL,
    REPRO_ID,
    REPRO_PATH,
    call,
    submit_plan,
)
from tests.fakes import LocalSandbox


class RecordingLLM(ScriptedLLM):
    """A ScriptedLLM that keeps the names of the tools offered at each call, and its messages."""

    def __init__(self, replies: list[LLMResponse]):
        super().__init__(replies)
        self.offered: list[list[str]] = []
        self.last_messages: list[dict] = []

    def complete(self, messages, tools):
        self.offered.append([tool["function"]["name"] for tool in tools])
        self.last_messages = messages
        return super().complete(messages, tools)


def run_planner(repo: Path, replies: list[LLMResponse], limits: Limits | None = None, llm=None):
    """Run the Planner part on a valid Tester result, node by node as the edges route it.

    Stops at END or where a local plan goes to the Coder. Returns the state and the log events.
    """
    limits = limits or Limits()
    (repo / "AGENTS.md").write_text("Keep functions short.\n")
    log = RunLog(repo.parent / "run.jsonl", echo=None)
    deps = AgentDeps(
        llm=llm or ScriptedLLM(replies), workspace=Workspace(repo), log=log,
        sandbox=LocalSandbox(repo), limits=limits, test_command=COMMAND,
    )  # fmt: skip
    planner, started = planner_deps(deps), deps.clock()
    state = initial_planner_state("add ignores its second argument", repo, limits)
    state |= {
        "steps": 3,  # the Tester's steps
        "repro_path": REPRO_PATH,
        "repro_test_ids": [REPRO_ID],
        "repro_output": f"==== FAILURES ====\n{repo}/pkg/__init__.py:2: AssertionError\n",
    }
    state |= start_planner_step(state, deps)
    nodes = {
        "planner": (lambda: planner_step(state, planner, started), next_after_planner),
        "planner_tools": (lambda: planner_tools_step(state, planner), next_after_planner_tools),
        "plan_check": (lambda: plan_check_step(state, deps), next_after_plan_check),
        "retry": (lambda: {}, lambda state: "planner"),
    }
    node = "planner"
    while node not in (END, "local"):
        step, edge = nodes[node]
        state |= step()
        node = edge(state)
    return state, log.events()


def test_the_canary_in_a_rules_file_is_redacted_before_the_planner_sees_it(repo: Path):
    sandbox = LocalSandbox(repo)
    (repo / "AGENTS.md").write_text(f"token: {sandbox.canary.value}\n")  # written by repo code
    log = RunLog(repo.parent / "run.jsonl", echo=None)
    deps = AgentDeps(
        llm=ScriptedLLM([]), workspace=Workspace(repo), log=log, sandbox=sandbox,
        test_command=COMMAND,
    )  # fmt: skip
    state = initial_planner_state("add ignores its second argument", repo, Limits())

    update = start_planner_step(state | {"repro_test_ids": [REPRO_ID]}, deps)

    first = update["messages"][1]["content"]
    assert sandbox.canary.value not in first and sandbox.canary.value not in update["rules"]
    assert Canary.REDACTED in first and Canary.REDACTED in update["rules"]  # the Coder's copy too
    leaks = [e for e in log.events() if e["event"] == "canary_leaked"]
    assert [(e["agent"], e["repo_map"], e["rules"]) for e in leaks] == [("planner", False, True)]


def test_a_local_plan_goes_to_the_coder_with_the_plan(repo: Path):
    final, events = run_planner(repo, [call("read_file", path="pkg/__init__.py"), submit_plan()])

    assert (final["status"], final["scope"]) == ("RUNNING", "local")
    assert (final["plan_files"], final["plan_errors"], final["steps"]) == (
        ["pkg/__init__.py"],
        0,
        5,
    )
    first = final["messages"][1]["content"]
    assert "You are the Planner agent" in final["messages"][0]["content"]
    assert f"- {REPRO_ID}" in first and "pkg/__init__.py: def add (1)" in first
    assert "Keep functions short." in first  # the rules files
    tools = [(e["agent"], e["tool"]) for e in events if e["event"] == "tool_call"]
    assert tools == [("planner", "read_file"), ("planner", "submit_plan")]

    coder = start_coder_with_plan_step(final)["messages"]

    assert "You are the Coder agent" in coder[0]["content"]
    plan_parts = (
        f"already exists: {REPRO_PATH}",
        "Files to change: pkg/__init__.py",
        "Root cause: add returns only a",
        "- add(1, 2) == 3",
        "Keep functions short.",
    )
    assert all(part in coder[1]["content"] for part in plan_parts)


def test_a_plan_with_too_many_files_ends_plan_only_with_the_plan_in_the_reason(repo: Path):
    files = [f"pkg/m{i}.py" for i in range(5)]

    final, events = run_planner(repo, [submit_plan(files=files)])

    assert (final["status"], final["scope"]) == ("PLAN_ONLY", "architectural")
    assert final["reason"].startswith(
        "the fix is too big for a run without a human: 5 files, more than 4. The plan: {"
    )
    assert json.loads(final["reason"].split("The plan: ", 1)[1])["files"] == files
    assert [e["reasons"] for e in events if e["event"] == "plan"] == [["5 files, more than 4"]]


def test_an_invalid_plan_gets_one_retry(repo: Path):
    final, _ = run_planner(repo, [submit_plan(files=[]), submit_plan()])

    assert (final["status"], final["scope"], final["plan_errors"]) == ("RUNNING", "local", 1)
    retry = [m for m in final["messages"] if "no valid plan yet" in (m["content"] or "")]
    assert len(retry) == 1 and "submit_plan refused the plan" in retry[0]["content"]


def test_two_invalid_or_missing_plans_end_failed_error(repo: Path):
    final, _ = run_planner(repo, [submit_plan(files=[]), NO_TOOL_CALL])

    assert (final["status"], final["plan_errors"]) == ("FAILED_ERROR", 2)
    assert final["reason"] == (
        "no valid plan after 2 tries: the Planner's reply did not call submit_plan"
    )


def test_the_planner_is_told_its_step_budget(repo: Path):
    final, _ = run_planner(repo, [submit_plan()], Limits(planner_max_steps=7))

    assert "You have 7 steps" in final["messages"][1]["content"]


def test_on_its_last_step_the_planner_is_offered_only_submit_plan(repo: Path):
    read = call("read_file", path="pkg/__init__.py")
    llm = RecordingLLM([read, submit_plan()])

    final, _ = run_planner(repo, [], Limits(planner_max_steps=2), llm=llm)

    assert (final["status"], final["scope"]) == ("RUNNING", "local")
    assert llm.offered[0] == ["read_file", "search_code", "submit_plan"]
    assert llm.offered[1] == ["submit_plan"]
    assert "last step" in llm.last_messages[-1]["content"]
    assert llm.last_messages[-1]["role"] == "user"


def test_at_its_step_cap_the_planner_ends_failed_error_with_no_retry(repo: Path):
    read = call("read_file", path="pkg/__init__.py")

    final, events = run_planner(repo, [read] * 5, Limits(planner_max_steps=2))

    assert (final["status"], final["plan_errors"], final["steps"]) == ("FAILED_ERROR", 1, 5)
    assert final["reason"].startswith("no valid plan: the Planner used its step cap (")
    assert [e["steps"] for e in events if e["event"] == "planner_step_cap"] == [5]
