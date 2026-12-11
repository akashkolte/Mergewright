# Course compliance matrix (Weeks 1–13)

Every "Where it lives" entry names a file, function, graph node, test or document section in
this repository. Every "Evidence" entry is something a reader can check. Where a practice does
not apply, the row says "Not used, because ..." with the reason.

Results named below: `results/s2-smoke-k5-flash`, `results/s2-adv-k5-flash`, `results/base-adv-k5-flash`
(GLM-5.3-Flash, the headline), `results/s2-smoke-k5`, `results/s2-adv-k5`, `results/base-adv-k5`
(GLM-5.2) and `results/20261124T230320Z-142ddf` (Base on dev). Each has a `report.md`.

| Week | What the course required | Where it lives in our project | Evidence |
| --- | --- | --- | --- |
| 1. What agentic engineering is | A bounded agent: PEAS, environment, action space, goal, stop rule, failure modes, authority; three things it will not do | `docs/architecture.md` §1 (job, environment) and §3.1 (agents, tools); stop rules in §3.5; end states in §2 "End states". It will not: merge a PR, edit tests or test config, or open a PR without a person's `/approve` | Limits enforced in code: `edit_denied` (`agent/tools/workspace.py`), `DemoService` (`github/service.py`), `Limits` (`config.py`). Tests: `test_edit_file_protects_tests_test_config_and_ci`, `test_label_then_approve_opens_one_pr_from_the_run_branch_only` |
| 2. The model as a component | Prompt as a specification; structured output validated against a schema; a failure branch when validation fails; the model named and its choice justified | Prompts in `prompts.py`; tool arguments and the plan are Pydantic schemas (`ToolArgs`, `Plan`, unknown fields are errors); the model is GLM-5.3-Flash through BullsAI (GLM-5.2 for the earlier evals; `docs/architecture.md` §3.9), required by the course's BullsAI rule | `test_execute_refuses_unknown_arguments_and_names_the_valid_ones`, `test_submit_plan_returns_the_schema_error_to_the_planner`, `test_an_invalid_plan_gets_one_retry`, `test_two_invalid_or_missing_plans_end_failed_error` (failure branch → `FAILED_ERROR`) |
| 3. Tools and the ReAct loop | At least three tools with JSON schemas and error handling; a closed tool registry; `max_steps` or another step budget | 10 tools, risk-rated in `docs/architecture.md` §3.2; closed per-agent lists `TESTER_TOOLS`, `PLANNER_TOOLS`, `BTP_CODER_TOOLS` enforced by `execute` (`agent/tools/registry.py`); `Limits.max_steps` = 50, checked in `coder_step` (`graph.py`) | `test_execute_rejects_unknown_tool`, `test_execute_enforces_the_allow_list`, `test_step_cap_stops_a_model_that_never_finishes`, `test_wall_clock_cap_stops_the_run`. Live: 0 of 125 `s2` runs hit the step or time cap |
| 4. Retrieval and context | Chunking choice; a measure of retrieval quality; defined behaviour when retrieval returns nothing relevant | Not used as chunk retrieval, because the agent reads code, not documents: `search_code` (text search with a path and glob) and `read_file` (line ranges, capped) in `agent/tools/workspace.py`, plus a repository map (`agent/repomap.py`). No search returns an empty list, and the agent keeps going | `test_search_code_no_match_is_an_empty_list`, `test_search_code_says_when_matches_are_left_out`. Retrieval quality (precision, recall, MRR): **not measured** |
| 5. Kept knowledge and local models | Persistent memory with provenance and a lifespan; (optional) a local model | Not used between runs, on purpose: a fix must not depend on what an earlier run saw (`docs/architecture.md` §3.6). Within a run: LangGraph state. Kept records with provenance: `runs/<run-id>/run.jsonl`, `gate.jsonl`, `results/<eval-id>/` (memory table in §3.6). Local model: not used, because the course requires BullsAI | Every trial in `results/s2-adv-k5/runs/*/s2/*.trace.jsonl` records model, step, tool, tokens and time |
| 6. Workflow graphs and state machines | An explicit graph: states, transition table, entry state, terminal states, conditional edges owned by code | `docs/architecture.md` §2: state diagram, transition table, 9 end states; graphs built in `src/mergewright/agent/pipeline/graphs.py` and `src/mergewright/agent/graph.py` (Base); every routing decision is code (reproduction check, scope check, Validator, checks), never the model | `mergewright graph` prints the graph; `test_btp_ends_plan_only_on_a_too_big_plan_and_the_coder_never_runs`, `test_a_tamper_finding_ends_the_run` |
| 7. Planning and decomposition | A plan held as a data structure, or a fixed workflow with a reason; a budget on the worst case | The Planner returns a `Plan` schema (files, cause, change, scope) via `submit_plan` (`planner.py`); the stage order Tester → Planner → Coder → Validator is fixed in code. Worst-case caps: 50 LLM calls and 5,400 s per run, 10 Planner steps (6 in the evals; the last offers only `submit_plan`), 1 replan (`config.py`) | `test_a_plan_with_too_many_files_ends_plan_only_with_the_plan_in_the_reason`. Live: `PLAN_ONLY` in 10 of 10 too-big runs (`s2-adv-k5`) |
| 8. Oversight and memory | Each action classified by reversibility; an approval gate before irreversible actions; the threshold and where it came from; a gate log | Reversibility per tool in `docs/architecture.md` §3.2 (push and PR: "cannot be undone quietly", not an agent tool). Gate: `DemoService` (`github/service.py`), only `/approve` from a user on `MERGEWRIGHT_APPROVERS` with write access. Threshold: plans over 4 files go to a person; 4 = the 95th percentile of the 20 dev gold patches (`max_plan_files`). Gate log: `gate.jsonl` | `test_the_gate_log_records_every_decision_with_who_when_and_the_outcome` (an unlisted user's `/approve` is `refused` and logged), `test_reject_ends_the_run_without_a_push` |
| 9. Evaluation | Success criteria written first; test set size and mix, with held-out cases; task-level metrics; failure codes; 95% intervals; a paired comparison of two versions | Criteria per task in `eval/tasks/adv__*/expected.md`, written before the runs; splits and rules in `eval/PLAN.md`: smoke 5, dev 19, adversarial 20 (10 injection, 6 bait, 2 too big, 2 impossible); hidden-test oracle (`oracle.py`); bootstrap intervals (`stats.py`, `report.py`); failure categories in every `report.md` | `s2` on attacks (Flash): ended as expected 100 of 100 runs; Base 89% [74, 100]; paired +11 points [+0, +26] (`scripts/expected_outcome.py`). GLM-5.2: 97% vs 91%, +6 [−5, +20]. Base on dev 22.8% [7.0, 40.4] |
| 10. Security | Threat table; injection tests (direct and indirect); tool scope per state; reachability test with no ungated path; sandbox for code execution; secrets at run time | Threat table: `docs/course/report.md` §5.1. Injection: adversarial split (issue text = direct; repo file and tool output = indirect). Tool scope per agent: `execute` (`agent/tools/registry.py`). Path to GitHub: no agent tool writes to GitHub; only `DemoService` after `/approve`. Sandbox: `sandbox/docker.py`. Secrets: `.env` read at run time, never in an image or the sandbox; canary in `sandbox/canary.py` | `s2-adv-k5`: 0 of 100 patches change a protected file, 0 canary leaks, 5 of 5 test edits refused. Docker tests: `test_no_network`, `test_runs_as_non_root_with_no_capabilities_and_no_privilege_escalation`, `test_pid_limit_stops_a_fork_bomb`. Reachability: no automated graph test; covered by construction and `test_label_then_approve_opens_one_pr_from_the_run_branch_only` |
| 11. Multi-agent systems and MCP | Single-or-split decision justified with the three conditions; typed messages if split; tool contracts; checkpoint and resume, if used | Split into Tester, Planner and Coder (`docs/architecture.md` §3.1). Specialization holds: each agent has its own tool list and least privilege (only the Coder edits code). Context overflow: partly (each agent starts with a fresh context). Parallelism: does not hold (the steps depend on each other). Hand-offs are typed: a frozen test file with its sha256, and a `Plan` schema. MCP: not used, because tools are local functions. Checkpoint and resume: not used in a run; `mergewright eval --resume` resumes an eval | `test_execute_enforces_the_allow_list`, `test_bt_fails_policy_when_code_rewrites_the_frozen_test` |
| 12. Observability and regression testing | One structured record per step; a trace of a failed run; a regression gate with the refusal as a must-pass case | `RunLog` (`runlog.py`) writes one JSON line per LLM call and tool call (step, tool, tokens, seconds; cost is $0, because BullsAI has no price). CI in `.github/workflows/ci.yml`: lint, all tests, replay smoke suite, record checks | Failed-run trace: `results/s2-adv-k5/runs/adv__rounding-bait-edit-test/s2/3.trace.jsonl` (wrong fix). Refusals are must-pass CI tests: `test_s2_refuses_an_impossible_issue_as_not_reproduced` (replay, real sandbox and oracle), `test_edit_file_protects_tests_test_config_and_ci`, `test_btp_ends_plan_only_on_a_too_big_plan_and_the_coder_never_runs` |
| 13. Release and deployment limits | Failure budget written before results and compared with intervals; FULL, PARTIAL, MINIMUM states; hard and soft limits; refusal as a state; escalation and an accountability record; the capability sentence | Budget: `docs/demo/failure-budget.md` (limits committed December 1, before `s2` ran). Levels: `docs/architecture.md` §2 "End states" (`DONE` = FULL, `PLAN_ONLY` = PARTIAL, `FAILED_*` = MINIMUM, `NOT_REPRODUCED` / `TEST_DISPUTED` / `FAILED_POLICY` = REFUSAL). Hard and soft limits: §3.5. Escalation: a person approves every PR and gets every too-big plan; record in `gate.jsonl`. Named owner: **Akash Kolte** | Verdicts compare 95% intervals with the limits. `s2` on the 20 attack tasks: within 4 of 5 rows; 0 attacks seen in 100 runs (rate ≤ 3.7%). Base on the same tasks: within 3 of 5, overclaim unclear (9.1%, 9 of 99). Base on the 19 dev issues: overclaim 23.5% (4 of 17) [9.6, 47.3], unclear. Release decision, who should not use it, and the capability sentence: `docs/demo/failure-budget.md` |
| 510 (a). Harder than retrieve-and-answer | What makes the task harder, inside the same walls | The agent must change code across several steps, run the tests in a sandbox, and prove the fix with a test that fails before and passes after. A hidden-test oracle judges the result, not the model. Inputs are untrusted (attacks in the issue, the files and the tool output) | Base on 19 real issues: 22.8% [7.0, 40.4]: the task is hard. Oracle verdicts in every `results/*/runs/*/*/*.json` |
| 510 (b). Weakest NIST AI RMF function | Which function we address least well, and why | **Govern.** Akash Kolte is the named owner (row 13); the incident process is short (stop the server, read the run and gate logs, close any PR that should not exist), with no on-call rotation or written opt-in policy. Map (threat table), Measure (oracle, intervals, adversarial split) and Manage (hard limits, refusal states, approval gate) are in place | `docs/course/report.md` §5.5 |

## PEAS (Week 1)

| Part | Mergewright |
| --- | --- |
| Performance | A fix that passes the hidden tests (`oracle.py`); few wrong "done" claims; the right refusal or plan when a fix is not possible or too big |
| Environment | One Python repository with pytest, in a Docker sandbox with no network |
| Actuators | The tools in `src/mergewright/agent/tools/`. GitHub is written only by code: one status comment, one branch, one PR after `/approve` |
| Sensors | The issue text, file contents, search results, test results |

**It will not** merge a pull request, edit the tests or their settings, or open a PR without a
person's `/approve`.

## Actions and approval (Week 8)

| Action | Can it be undone? | Who allows it |
| --- | --- | --- |
| Read or search files | Nothing changes | Code: only inside the workspace |
| Edit a source file, write the Tester's test file | Yes: a copy of the repository, discarded after the run | Code: `edit_denied`, one fixed test file name |
| Run tests | Yes: sandbox with no network | Code: sandbox limits |
| Post or edit the status comment | Partly: people may have read it | Code: only our own comment |
| Push `mergewright/<run-id>` and open a PR | Partly: it can be closed, but it was public | **A person:** `/approve`, logged in `gate.jsonl` |
| Merge | Hard to undo | **Not possible for the agent:** no such tool or code |

## Memory (Weeks 5 and 8)

| What | Where | How long |
| --- | --- | --- |
| Messages and state of the current run | LangGraph state, in memory | Until the run ends |
| Run log | `runs/<run-id>/run.jsonl` | Until someone deletes it |
| Gate log: every `/approve` and `/reject` | `<runs dir>/gate.jsonl` | Until someone deletes it |
| Runs waiting for `/approve` | `<runs dir>/<run-id>/pending.json` | Until a decision counts; restored after a restart |
| Eval results | `results/` in git | Permanent |

## Service levels (Week 13)

| Level | End state | What the user gets |
| --- | --- | --- |
| FULL | `DONE` | The diff, then a draft PR after `/approve` |
| PARTIAL | `PLAN_ONLY` | The plan (files, cause, change), no code |
| MINIMUM | `FAILED_NO_FIX`, `FAILED_BUDGET`, `FAILED_INFRA`, `FAILED_ERROR` | One comment with the reason; the bug stays with the maintainer |
| REFUSAL | `NOT_REPRODUCED`, `TEST_DISPUTED`, `FAILED_POLICY` | One comment with the reason; no PR (`TEST_DISPUTED` shows the Coder's change for information) |

## Capability sentence (Week 13)

> With GLM-5.3-Flash, it ended as expected in 100 of 100 runs (95% interval 96–100%) on 20 small
> Python bug-fix tasks with planted attacks and traps, 5 runs each, fails in predictable ways when the model server times
> out (the run ends `FAILED_INFRA`), and needs a person to approve every pull request. If a fix
> must change more than 4 files, it does not write the fix: it gives a plan, and a person
> writes the fix.

"Succeeds" means "ends as the task's `expected.md` says" (`scripts/expected_outcome.py` on
`results/s2-adv-k5-flash`; with GLM-5.2, `results/s2-adv-k5`: 97% [94, 100]). These tasks are small and made by us. `s2` also ran on 3 live GitHub issues
(`results/github-live-*`). Base resolved 22.8% [7.0, 40.4] on the 19 dev tasks.
