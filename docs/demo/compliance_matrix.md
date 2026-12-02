# Course compliance matrix (Weeks 1–13)

Mergewright, CSE 510, Fall 2026. Every "where" entry is a file, function, graph node or test in this
repository. "Not measured", "not built" and "partial" mean exactly that.

**Which agent the numbers describe.** Live results exist for `base` (one Coder and a test gate) and
for `tester-only`. The newer systems `b_t` (Tester first) and `b_tp` (Tester, then Planner) pass
their tests and recorded runs. **They have no live dev results.**

Paths without a folder are in `src/mergewright/`. Base results are in
`results/20261124T230320Z-142ddf/` (GLM-5.2, 19 dev tasks, 3 trials each). Tester results are in
`results/20261130T033036Z-60c118/`.

| Week | What the course required | Where it lives in our project | Evidence |
| --- | --- | --- | --- |
| **1. What agentic engineering is** | A bounded agent: PEAS, environment, action space, goal, stop rule, failure modes, authority; three things it will not do | PEAS below. Limits: `config.py` `Limits`. Tool lists: `tools.py`. End states: `graph.py` `Status`. Will-not-do list: `docs/report.md` Section 1.3 | `test_step_cap_stops_a_model_that_never_finishes`, `test_wall_clock_cap_stops_the_run` |
| **2. The model as a component** | Prompt written as a specification; structured output validated against a schema; a failure branch when validation fails; the model named and its choice justified | `prompts.py`. Schemas: `tools.py` (pydantic), `planner.py` `Plan`. Failure branch: node `plan_check` gives one retry, then `FAILED_ERROR`. Model: GLM-5.2 on the UB gateway | `test_an_invalid_plan_gets_one_retry`, `test_two_invalid_or_missing_plans_end_failed_error`, `test_execute_rejects_invalid_arguments`. Model choice: the course gateway serves it and it needs no personal key; we did not compare it with other models on the full dev set |
| **3. Tools and the ReAct loop** | At least three tools with JSON schemas and error handling; a closed tool registry; a step budget | `tools.py` `TOOLS` (closed), `execute`; one tool list per agent: `CODER_TOOLS`, `BT_CODER_TOOLS`, `TESTER_TOOLS`, `PLANNER_TOOLS`. Loop and cap: `graph.py` `coder_step` (50 model calls) | `test_every_tool_has_a_valid_schema`, `test_execute_rejects_unknown_tool`, `test_execute_enforces_the_allow_list`. 31 of 57 Base trials were stopped by the 50-call cap (`FAILED_BUDGET`) |
| **4. Retrieval and context** | Chunking choice; a measure of retrieval quality; defined behavior when nothing relevant is found | **Not used as chunk retrieval**, because code search needs exact names, which plain text search finds. Instead: `tools.py` `search_code`, and `repomap.py` (a file and symbol list, at most 8,000 characters) | No match returns an empty list: `test_search_code_no_match_is_an_empty_list`. Retrieval quality: **not measured**. A related count: 5 of 44 failed Base trials are labelled "localization miss" (`labels.json`) |
| **5. Kept knowledge and local models** | Persistent memory with provenance and a lifespan; (optional) a local-model configuration | **Not used between runs**, because each issue is independent, and text kept from one untrusted repository could attack the next run. Kept per run: `runs/<run-id>/run.jsonl` (`runlog.py`), see the memory table below. Any OpenAI-compatible server can be set in `.env` | `test_live_settings_for_an_openai_compatible_server`. A local model: not measured |
| **6. Workflow graphs and state machines** | An explicit graph: states, transition table, entry state, terminal states, conditional edges owned by code | `pipeline.py` (`build_bt_graph`, `build_btp_graph`, edges `next_after_repro_check`, `next_after_plan_check`), `graph.py` (`next_after_coder`, `next_after_validator`). Table: the `pipeline.py` docstring | `mergewright graph` prints the Base graph. `test_graph_has_the_expected_nodes_and_edges`, `test_the_planner_edges_read_only_the_typed_state` |
| **7. Planning and decomposition** | A plan held as a data structure, or a fixed workflow with a reason; a budget on the worst case | `planner.py` `Plan` (typed) and `scope_check`: over 4 files, a public API change or a new module ends as `PLAN_ONLY`. Worst case: `config.py` `Limits` (50 model calls, 3 test attempts, 5,400 s). **No cap on tokens or dollars** | `test_a_plan_with_too_many_files_ends_plan_only_with_the_plan_in_the_reason`, `test_the_limit_is_the_one_taken_from_the_dev_gold_patches` (the 4 comes from the 20 dev fixes). Live: not measured |
| **8. Oversight and memory** | Each action classified by reversibility; an approval gate before irreversible actions; the threshold and its origin; a gate log | Gate: `github/service.py` `_decide` (allow-list **and** write access) before `_open_pr`. Action table below. Threshold: every PR needs a person; there is no score | `test_label_then_approve_opens_one_pr_from_the_run_branch_only`, `test_reject_ends_the_run_without_a_push`, `test_approve_counts_only_after_the_diff_comment_is_written`. **Partial:** decisions go to the server's console and the issue thread; there is no gate log file. `/approve` names no run |
| **9. Evaluation** | Success criteria written first; test set size and mix, with held-out cases; task-level metrics; failure codes; 95% intervals; a paired comparison of two versions | Rules first: `eval/PLAN.md`. Judge: `oracle.py` (hidden tests). Statistics: `stats.py`, `report.py`. Labels: `labels.json` | Base resolves **22.8% [7.0, 40.4]**: 13 of 57 trials, 19 tasks. 4 tasks have a test gate that no correct fix can pass; without them **28.9% [8.9, 51.1]**, 15 tasks. Tester alone: **31.6% [14.0, 50.9]**. Failure labels for all 44 failed trials. **Missing:** held-out result and paired comparison of two versions. The dev tasks were also used for tuning |
| **10. Security** | Threat table; injection tests (direct and indirect); tool scope per state; reachability test with no ungated path; sandbox; secrets at run time | Threats: `docs/report.md` Section 5.1. Edit guard: `tools.py` `_edit_denied`. Sandbox: `sandbox/docker.py`. Fake secret: `sandbox/canary.py`. Real keys: `.env` at run time, not in the image (`.dockerignore`) | `tests/test_sandbox_docker.py`: no network, non-root, memory and process limits. `test_edit_file_protects_tests_test_config_and_ci`, `test_a_diff_that_contains_the_canary_fails_the_run_and_is_withheld`. Base: 1 edit of a test file blocked (`reata__sqllineage-369`, trial 3) and 0 leaks of the fake secret flagged in 2,445 tool calls; nobody attacked it in those runs. **Missing:** injection tests and a reachability test |
| **11. Multi-agent systems and MCP** | The single-or-split decision justified with the three conditions; typed messages if split; tool contracts; checkpoint and resume, if used | Split: Tester, Planner, Coder (`pipeline.py`). Specialization holds: the test must not come from the agent that writes the fix. Context overflow: partly (each agent starts with a fresh message list). Parallelism: no, they run in order. Typed state: `pipeline.py` `TesterState`, `PlannerState` | `test_only_the_tester_may_write_the_test_and_the_coder_cannot_edit_it`, `test_the_planner_can_only_read_and_submit`, `test_bt_fails_policy_when_code_rewrites_the_frozen_test`. MCP: not used, the tools are local functions. Resume: eval trials only (`mergewright eval --resume`), not a single run |
| **12. Observability and regression testing** | One structured record per step (state, tool, latency, tokens, cost); a trace of a failed run; a regression gate with the refusal as a must-pass case | `runlog.py`, events `llm_call` (tokens, seconds) and `tool_call` (agent, tool, result, seconds) in `graph.py`. Cost is computed per eval trial, not per step. Gate: `.github/workflows/ci.yml` | Failed-run trace: `results/20261124T230320Z-142ddf/runs/xonsh__xonsh-5013/base/3.trace.jsonl`. CI runs on every push and includes refusals: `test_two_bad_tries_end_not_reproduced`, `test_btp_ends_plan_only_on_a_too_big_plan_and_the_coder_never_runs` |
| **13. Release and deployment limits** | Failure budget written before results and compared with intervals; FULL, PARTIAL, MINIMUM states; hard and soft limits; refusal as a state; escalation and an accountability record; the capability sentence | Refusal states: `graph.py` `Status` (`NOT_REPRODUCED`, `PLAN_ONLY`, `TEST_DISPUTED`). Service levels and capability sentence below. Hard limits: `config.py`, `tools.py`, the sandbox. Soft limit: `/approve` | `test_bt_ends_not_reproduced_and_the_coder_never_runs`, `test_a_dispute_after_editing_and_running_the_test_ends_the_run`. **Missing:** a failure budget written before the results, and a named owner |
| **510 (a). Harder than one-source question answering** | What makes the task harder, inside the same walls | It must change code it has not seen, over many dependent steps, and tests it never sees judge the result: `oracle.py`. It also runs untrusted code: `sandbox/docker.py` | Mean 35.5 model calls per Base trial. 4 of 17 Base "done" claims failed the hidden tests (`report.md` in the Base results) |
| **510 (b). NIST AI RMF function addressed least well** | Which of Govern, Map, Measure, Manage, and why | **Govern.** We have no named owner, no incident process and no rule for who may change the approver list. `docs/report.md` Section 5.7 lists the other functions | `MERGEWRIGHT_APPROVERS` in `.env.example` is the only written authority today |

## PEAS (Week 1)

| Part | Mergewright |
| --- | --- |
| Performance | A fix that passes the hidden tests (`oracle.py`); few wrong "done" claims |
| Environment | One Python repository with pytest, in a Docker sandbox with no network |
| Actuators | The tools in `tools.py`. GitHub is written only by code: one status comment, one branch, one PR |
| Sensors | The issue text, file contents, search results, test results |

**It will not** merge a pull request, edit the tests or their settings, or run repository code
outside the sandbox.

## Actions and approval (Week 8)

| Action | Can it be undone? | Who allows it |
| --- | --- | --- |
| Read or search files | Nothing changes | Code: only inside the workspace |
| Edit a source file, write the Tester's test file | Yes: a copy of the repository, discarded after the run | Code: `_edit_denied`, one fixed test file name |
| Run tests | Yes: sandbox with no network | Code: sandbox limits |
| Post or edit the status comment | Partly: people may have read it | Code: only our own comment |
| Push `mergewright/<run-id>` and open a PR | Partly: it can be closed, but it was public | **A person:** `/approve` |
| Merge | Hard to undo | **Not possible for the agent:** no such tool or code |

## Memory (Weeks 5 and 8)

| What | Where | How long |
| --- | --- | --- |
| Messages of the current run | Graph state, in memory | Until the run ends |
| Run log | `runs/<run-id>/run.jsonl` | Until someone deletes it |
| Runs waiting for `/approve` | Memory of the server | Lost if the server stops |
| Eval results | `results/` in git | Permanent |

## Service levels (Week 13)

| Level | When | What the user gets |
| --- | --- | --- |
| FULL | `DONE` | The diff, then a PR after `/approve` |
| PARTIAL | `PLAN_ONLY` (`b_tp` only) | The plan, no code |
| MINIMUM | `NOT_REPRODUCED`, `TEST_DISPUTED`, any `FAILED_*` state | One comment with the reason; the bug stays with the maintainer |

## Capability sentence (Week 13)

> It succeeds 22.8% of the time (95% interval 7.0%–40.4%) on 19 real Python bug reports from our dev
> set, fails in predictable ways on bugs that need more steps than its limit, and needs a person for
> approving every pull request and for every merge.

This sentence describes the Base agent. The dev set is not held-out.
