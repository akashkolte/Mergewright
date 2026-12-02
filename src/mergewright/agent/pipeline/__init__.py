"""The Phase 2 pipeline: agents and checks around the Coder (docs/plans/phase-2.html).

The Tester starts every system but base_l, s0 and s1, which are described last. It is an LLM
agent that writes one test showing the bug; the check is code that decides if the test is good
enough (repro.py). Code, never an LLM, decides where the run goes next.

The Tester part, the same in all systems that have it:

    START -> tester -> tester_tools -> tester ...   (the Tester reads code and writes its test)
             tester_tools -> repro_check            (the Tester called submit_test)
             tester -> repro_check                  (the Tester replied without a tool call,
                                                     or used its own step cap: no retry then)
             repro_check -> tester                  (not valid, one retry left)
             repro_check -> END                     (not valid twice: NOT_REPRODUCED)
             tester -> END                          (FAILED_BUDGET, FAILED_INFRA or FAILED_ERROR)

When the test is valid:

    tester-only (step 18a):  repro_check -> reproduced -> END  (DONE; no Coder)
    b_t (step 18b):          repro_check -> start_coder -> coder ...  (Base's loop, where the
                             Validator also requires the Tester's tests to pass, and the
                             Coder may end the run with dispute_test: TEST_DISPUTED)

    b_tp (step 19):          repro_check -> start_planner -> planner ...  (the Planner part,
                             below; a local plan goes to start_coder_with_plan -> coder ...)

The Planner part (b_tp). The Planner only reads, then submits its plan; the check is code
(planner.scope_check):

    start_planner -> planner -> planner_tools -> planner ...  (the Planner reads code)
                     planner_tools -> plan_check              (the Planner called submit_plan)
                     planner -> plan_check                    (no tool call, or its own step cap)
                     plan_check -> start_coder_with_plan      (a valid, local plan)
                     plan_check -> END                        (an architectural plan: PLAN_ONLY)
                     plan_check -> planner                    (no valid plan, one retry left)
                     plan_check -> END                        (no valid plan twice, or at the
                                                               Planner's step cap: FAILED_ERROR)

The replan (b_tp, P2-16), once per run. The code goes back to its start, and the Planner gets the
rejected plan, the Coder's change, the last failures and the reason:

    tools -> start_replan -> planner       (the Coder called plan_wrong)
    validator -> start_replan -> planner   (the tests fail, and: the same tests failed on the
                                            attempt before, or the change is outside the plan)
    tools, validator -> END                (a second time: FAILED_NO_FIX, "replan used")
    plan_check -> END                      (the rejected plan again: FAILED_NO_FIX)

b_tp also has base_l's ledger and loop guards (below).

s2 (step 20) is b_tp, where the Validator also runs the checks on the patch (checks/) once all
tests pass:

    validator -> coder                     (a blocking finding: a rejected attempt)
    validator -> END                       (a tamper finding: FAILED_POLICY)

base_l (P2-L, D11) is Base's loop with the attempt ledger and two loop guards. It has no Tester:

    START -> coder -> tools -> coder ...   (as in Base)
             tools -> END                  (the same tool call again and again: FAILED_NO_FIX)
             validator -> coder            (rejected; an identical change is not tested again)

The ablations (P2-27, spec Section 9.2). They have no Tester, ledger, guards, replan or checks:

    s0:  START -> start_planner -> planner ...   (the Planner part; the Planner gets no test)
         a local plan -> start_coder -> coder -> tools -> coder ...   (no run_tests)
         coder, tools -> validator -> END        (once: DONE or FAILED_NO_FIX)

    s1:  START -> coder -> tools -> coder ...    (as in Base)
         coder, tools -> validator -> END        (finished_step: DONE with no test run)

The Tester and the Planner reuse the Coder's agent nodes (graph.coder_step and
graph.tools_step), with their own names, tools and step caps. See "Step 18 low-level design" and
P2-15 in docs/plans/phase-2-prs.md.
"""

from mergewright.agent.pipeline.edges import (
    next_after_plan_check,
    next_after_planned_tools,
    next_after_planned_validator,
    next_after_planner,
    next_after_planner_tools,
    next_after_start_replan,
)
from mergewright.agent.pipeline.graphs import (
    build_base_l_graph,
    build_bt_graph,
    build_btp_graph,
    build_s0_graph,
    build_s1_graph,
    build_s2_graph,
    build_tester_only_graph,
)
from mergewright.agent.pipeline.ledger import (
    start_base_l,
)
from mergewright.agent.pipeline.planning import (
    initial_planner_state,
    plan_check_step,
    planner_deps,
    planner_step,
    planner_tools_step,
    start_coder_with_plan_step,
    start_planner_step,
    start_replan_step,
    start_s0,
    start_s1,
)
from mergewright.agent.pipeline.tester import (
    frozen_test_changed,
    initial_tester_state,
)

__all__ = [
    "build_base_l_graph",
    "build_bt_graph",
    "build_btp_graph",
    "build_s0_graph",
    "build_s1_graph",
    "build_s2_graph",
    "build_tester_only_graph",
    "frozen_test_changed",
    "initial_planner_state",
    "initial_tester_state",
    "next_after_plan_check",
    "next_after_planned_tools",
    "next_after_planned_validator",
    "next_after_planner",
    "next_after_planner_tools",
    "next_after_start_replan",
    "plan_check_step",
    "planner_deps",
    "planner_step",
    "planner_tools_step",
    "start_base_l",
    "start_coder_with_plan_step",
    "start_planner_step",
    "start_replan_step",
    "start_s0",
    "start_s1",
]
