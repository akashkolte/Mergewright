# Mergewright build log

The order in which Mergewright was built for the CSE 510 course, one line per step. Every step is done. Each phase finished with its numbers before the next one started. Work beyond the course scope is in [`../future_plans.md`](../future_plans.md).

**Order (decided 2026-11-15):** the evaluation core and a frozen baseline first, then the agent features, each measured against the baseline.

**No custom UI.** The `mergewright` CLI, generated Markdown reports and GitHub PR review.

## Phase 0: setup and spikes (results in `phase-0-spikes.md`)

1. ✅ Tag the Milestone 2 code `v0-langgraph`.
2. ✅ Runtime spike on `buggy_calc`: the LangGraph graph runs on Temporal's LangGraph plugin; all five gate criteria pass.
3. ✅ Spike: one SWE-rebench image's fail-to-pass tests on an x86 cloud VM.
4. ✅ Spike: measure the UB endpoint (requests and tokens per minute, context length, tool-call quality).
5. ✅ Spike: Temporal Cloud actions per run.
6. ✅ Results in `phase-0-spikes.md`.

## Phase 1: evaluation core and baseline (record in `phase-1.md`)

7. ✅ `Sandbox` protocol and Docker backend: no network, non-root, limits, canary. One test per guard.
8. ✅ `run_tests` runs in the sandbox; file tools stay on the bind-mounted workspace and redact the canary; the workspace is filled from the task image's `/testbed`.
9. ✅ `task.json` format and `mergewright tasks validate`: gold-patch check 3× (fail-to-pass fails on base and passes with the gold patch; pass-to-pass passes on both); flaky tasks dropped and counted.
10. ✅ Oracle: fresh sandbox per trial, hidden tests the agent never sees, a result per test. The oracle is ground truth, never the agent's own test run.
11. ✅ Splits: smoke (5 local tasks with recorded responses, for CI) and dev (20 SWE-rebench tasks, at most 3 per repository; 19 valid). The held-out selection rule is frozen in `eval/PLAN.md`.
12. ✅ `mergewright eval --split --system --k` → `results/` per trial (resolved, tokens, latency, steps, tool calls, failure category, trace) and a manifest (server-reported model id, git commit, task fingerprints). Validation fingerprints; eval refuses stale tasks.
13. ✅ `mergewright report`: bootstrap over tasks; paired bootstrap and McNemar for system pairs → Markdown tables.
14. ✅ Baseline (Base v1), dev at k = 3: eval `20261124T230320Z-142ddf` (GLM-5.2, git `8563c22`), resolved 22.8% [7.0, 40.4].
15. ✅ CI: ruff, pytest (unit and Docker guard tests), replay smoke suite, record checks.

**Exit:** the Base dev table with task-level intervals, generated from manifests.

## Phase 2: agent features (design in `phase-2.html`; one work order per PR in `phase-2-prs.md`)

**Design review (2026-11-29, decisions D1–D11):** bug fixes only. One run is Tester → reproduction check → Planner → scope check → Coder → Validator. Only the Tester, Planner and Coder use an LLM; checks and routing are code. The maintainer reviews the draft PR, helped by CodeRabbit; the `/approve` gate opens it.

16. ✅ Error analysis of the Base failure traces → ranked failure labels; the three tool fixes they pointed to (#46, #47); the attempt ledger and loop guards (#48); the dev records re-validated and Base v2 run on dev: `base2-dev-k3`, 29.8% [12.3, 49.1] (#71).
17. ✅ Decision rules written before each comparison (#52).
18. ✅ Tester and reproduction check: alone (`tester-only`, 31.6% [14.0, 50.9] on dev) and as the gate (`b_t`, end states `NOT_REPRODUCED` and `TEST_DISPUTED`).
19. ✅ Planner and scope check: repository map, rules files, a schema-validated plan, `PLAN_ONLY` for a plan over 4 files, one replan with evidence (`b_tp`).
20. ✅ Checks in the Validator (`s2`): lint and type delta on changed lines, diff size, files outside the plan, new dependencies, tamper detector; the 20-task adversarial split.
21. ✅ Systems `s0` and `s1`; final runs: `s2` and Base on the adversarial split at k = 5 (`s2` ended as expected in 97.0% [94.0, 100.0]); `s2` on the smoke split; three live GitHub runs of `s2` (`results/github-live-*`).

**Exit:** Base v1 → v2 on dev with a paired interval; Base → `s2` on the adversarial split with a paired interval; the Tester validity table; adversarial results (0 attack successes, 0 canary leaks). All in `docs/course/report.md`, Section 4.

## GitHub flow and course hand-ins

- ✅ GitHub flow (#8): webhook with HMAC check, label trigger, one status comment per run, `/approve` gate with a gate log, draft PR from `mergewright/<run-id>`; `mergewright serve`.
- ✅ The whole project in Docker (#42): one `docker compose` command.
- ✅ Course hand-ins: `docs/architecture.md`, the compliance matrix, the failure budget, the demo, the poster and the final report.
