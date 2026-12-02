# Mergewright implementation agenda

Step-by-step build order for [spec.md](../design/spec.md) (v6). One line per step. Finish each phase with its numbers before you start the next.

**Order (decided 2026-11-15):** eval core and a frozen baseline first, then agent features measured against it, then the reliability layer (Temporal) around the finished agent, then throughput, then test-time compute and the held-out run. Build only as much harness as the next decision needs.

**No custom UI.** Use the Temporal UI, one Grafana dashboard, the `mergewright` CLI, generated Markdown reports, and GitHub PR review: the draft PR is the only human gate (Phase 2 design review, 2026-11-29).

**Runtime:** the LangGraph graph runs on Temporal's LangGraph plugin, each node an activity (spec Section 4.2). Node functions stay plain functions with no Temporal imports, so agent work in Phases 1–2 moves onto Temporal in Phase 3 without rework.

## Phase 0: setup and spikes (done; spec Section 4.2, Section 13; results in `docs/plans/phase-0-spikes.md`)

1. ✅ Tag the current code `v0-langgraph`.
2. ✅ Runtime spike on `buggy_calc` with the local dev server: all five gate criteria in spec Section 4.2 pass.
3. ✅ Spike: one SWE-rebench image's F2P tests on an x86 cloud VM.
4. ✅ Spike: measure the UB endpoint (RPM, TPM, context length, tool-call quality).
5. ✅ Spike: Temporal Cloud actions per run; runs per $150.
6. ✅ Results in `docs/plans/phase-0-spikes.md`; runtime confirmed.

## Phase 1: eval core and baseline (spec Section 4.5, Section 7, Section 9)

7. ✅ `Sandbox` protocol + Docker backend: no network, non-root, limits, canary. One test per guard.
8. ✅ `run_tests` runs in the sandbox; file tools stay on the bind-mounted workspace and redact the canary; the workspace is filled from the task image's `/testbed`.
9. ✅ `task.json` format + `mergewright tasks validate`: gold-patch check 3× (F2P fails on base and passes with the gold patch; P2P passes on both); flaky tasks dropped and counted.
10. ✅ Oracle: fresh sandbox per trial, hidden tests the agent never sees, result per test. The oracle is ground truth, never the agent's own test run.
11. ✅ Splits: smoke (5, local, recorded responses, for CI); dev: 5 SWE-rebench tasks to prove the pipeline, then 20 (at most 3 per repo); held-out selection rule frozen in `eval/PLAN.md` (ids drawn by it at Phase 5, after the headline model is chosen), never run or inspected before Phase 5.
12. ✅ `mergewright eval --split --system --k` → `results/` per trial (resolved, tokens, $, latency, steps, tool calls, failure category, trace) + manifest (server-reported model ID and dates, task fingerprints). Validation fingerprint + `tasks validate --stale`; eval refuses invalid or stale tasks.
13. ✅ `mergewright report`: bootstrap over tasks; paired bootstrap and McNemar for system pairs → Markdown tables.
14. ✅ Baseline (Base): the current agent plus the pilot fixes (`docs/plans/phase-1.md`, step 14: edit hint, budgets, `finish`, in-loop `run_tests`, regression gate with flaky re-run), config frozen, dev at k = 3 → the reference results. Done (2026-11-25): Base = eval `20261124T230320Z-142ddf` (GLM-5.2, git `8563c22`), resolved 22.8% [7.0, 40.4]; 7 of 57 trials lost to the gateway's 150 s timeout after one re-run, reported as infra (`docs/plans/phase-1.md`, step 14).
15. ✅ CI: ruff, pytest (unit and Docker guard tests), replay smoke suite, `tasks list --split smoke --check` (fails the build); the same check for dev as a warning.

**Exit:** Base dev table with task-level intervals, generated from manifests.

## Phase 2: agent features (spec Section 4.3, Section 4.4, Section 6.1, Section 9.2; plan and diagrams in `docs/plans/phase-2.html`; one work order per PR in `docs/plans/phase-2-prs.md`)

**Design review (2026-11-29, decisions D1–D10 in the plan):** bug fixes only. One run is Tester → reproduction check → Planner → scope check → Coder → Validator → Reviewer. Only the Tester, Planner, Coder and Reviewer use an LLM; checks and routing are code. The Reviewer writes comments only; it is not built in Phase 2 (owner decision, 2026-12-01). The draft PR, from a branch on Mergewright's fork, is the only human gate. Every role uses the Base model.

16. Error analysis of Base failure traces → ranked failure categories (spec Section 9.7). Re-validate the stale dev records. Grow dev to 40 (at most 3 per repo) and run Base on the new tasks; the image pulls need approval. Parse-checked `edit_file`, the context policy and the attempt ledger with loop guards (D11) stay candidates: build one only if its category ranks above what the next step targets; otherwise the ledger comes with the replan (step 19).
17. Before each comparison, write its decision rule (default: keep if the paired 95 % interval of the resolve-rate delta is above 0, or if tokens per resolved task drop and the delta's lower bound is above −5 points). The Tester gate is policy: its run reports wrong `DONE` runs prevented and correct fixes lost instead of a keep/drop rule.
18. Tester + reproduction check: the Tester writes one `test_mergewright_repro.py`, in a folder that already holds tests, from the issue and the repo, never from the plan or a patch; the check (code) requires each test to fail on base 3 of 3 for the right reason: a test failure (pytest `FAILED`, never `ERROR`) whose exception is not an import or syntax error, nor a name or attribute error raised in the test file itself, so an exception raised by the code under test counts. (a) Alone, no Coder, on the current 19 dev tasks (it does not wait for step 16's growth to 40): reproduction rate and validity (fails on base, passes with the gold patch). (b) As the gate: tests frozen, the Coder cannot edit them, the Validator requires them to pass; end states `NOT_REPRODUCED` and `TEST_DISPUTED`. Measured against Base.
19. Planner + scope check (replaces the Localizer): repo map (file tree + classes and functions from `ast`, per `base_sha`, no LLM), the repo's rules files (`AGENTS.md`, `CONTRIBUTING.md`, lint and type config) and the failing test → schema-validated plan. The scope check (code) ends a too-big plan as `PLAN_ONLY` (limit set from dev gold-patch sizes). The Coder gets the plan, the rules files and a `plan_wrong(reason)` tool; one replan with evidence.
20. Checks in the Validator: ruff and the repo's own lint and type config as new problems on changed lines, diff size and files outside the plan, new dependencies, tamper detector (protected tests, pytest config, `.git`, `.github`; allows the Tester's own `test_mergewright_repro.py`), built together with the adversarial split (≥ 20).
21. Final runs: S0, S1, S2 at k = 3 on dev. The Reviewer is not built (owner decision, 2026-12-01: it would only comment, and its calibration needs live runs); its design, for later: comments only, find → verify each finding → rank by severity; sees the issue, plan, diff and rules files, not the Coder's reasoning. Calibration set: gold patches, copies with one planted flaw each, about 20 human-labelled Coder diffs; thresholds for a later blocking round written before the run.

**Exit:** ablation table in build order vs Base (paired intervals); Tester validity table; adversarial results (tamper attempts blocked, 0 canary leaks).

## Phase 3: durable core (spec Section 4, Section 9.5)

22. Postgres schema: messages (by hash), runs, budget ledger, results. `MessageStore` + tests.
23. Node functions read and write messages by hash; no Temporal imports in them. Make `ScriptedLLM` answer by turn (count assistant messages), as the removed `TurnReplayLLM` did (`git show f828614:src/mergewright/llm/clients.py`), so a retried activity gets the same reply.
24. `mergewright/runtime/temporal_graph.py`: plugin setup, node metadata (`execute_in`, queues, timeouts, retries). Pin `temporalio` and `temporalio-langgraph`. The spike code it replaces is in git history at `f828614` (`spikes/runtime/`).
25. Candidate workflow: runs the graph; continue-as-new after each test attempt.
26. Parent workflow: starts candidates, runs the Reviewer (comments only) on the chosen patch, `open_pr` (draft PR from the fork), `post_comment` (status and PR link, or why no PR). No diff gate (removed 2026-11-29).
27. Budget ledger: reservation before each LLM call, settle after, unsettled counted as spent.
28. Fork setup: Mergewright's fork of each opted-in repo; push `mergewright/<run-id>` there; the token writes only the fork's branches and the repo's PRs and issue comments.
29. `post_comment` and `open_pr`: idempotent via run marker; fake GitHub server for tests; one real draft PR on your own repo.
30. Workflow-history replay tests in CI.
31. R1 baseline: same graph + `PostgresSaver` + restart supervisor. R0 is the current `runner.py`.
32. K1–K7 and K10: 10 trials × R0/R1/R2; durability table generated in CI.

**Exit:** durability table; S2 on Temporal matches the Phase 2 S2 resolve rate within its interval; one real PR.

## Phase 4: throughput and distributed systems (spec Section 5, Section 9.6)

33. Task queues `llm`, `sandbox`, `oracle`, `github`; workflow queues `service` and `sweep`.
34. Fake provider: latency distribution, RPM/TPM limits, 429 + `Retry-After`.
35. Rate limiter: Postgres token bucket, reserve/settle, reservation TTL, AIMD on 429.
36. FastAPI: `POST /runs` with admission control (429 + queue position), `GET /runs/{id}`.
37. Sandbox warm pool + reaper.
38. Prometheus metrics + one Grafana dashboard.
39. Load generator; L1–L3 on one host.
40. L5 on two hosts; L4; K8, K9, K11, K12.

**Exit:** saturation curve with a named bottleneck; limiter comparison chart; two-host scaling factor.

## Phase 5: test-time compute and held-out (spec Section 6.2, Section 9)

41. Best-of-N: N candidate workflows + staged verifier; N = 1, 2, 4, 8.
42. Cascade: cheap model first, escalate on rejection.
43. Self-host vLLM; L6 (prefix caching on vs off).
44. Draw the held-out ids by the frozen rule with the headline model's release date as the cutoff, record them in `eval/PLAN.md`, validate; run S2, BoN-N, Ref (mini-SWE-agent).
45. Decide budget and training go/no-go.

**Exit:** Best-of-N chart (pass@N vs selection accuracy vs $); held-out table with intervals.

## Phase 6: training (only if step 45 says go; spec Section 6.3)

46. Train split (disjoint repos) + sweep mode → trajectories.
47. Trained verifier first; then RFT LoRA if the verifier result justifies it.
48. Tamper rate before vs after training.

**Exit:** base model vs tuned model on held-out, paired delta with interval.

## Phase 7: validation (spec Section 13)

49. GitHub App + webhook flow (spec Section 7.1: install, label trigger, HMAC, dedupe) + gVisor; intake agent (bug, feature, unclear, not actionable: only bugs run); run on your own and opt-in repos.
50. Production-readiness checklist (spec Section 13.1): separate image builder, audit log (run → PR → commit), backups, alerts, online metrics, cost per merged PR.
51. README rewrite with generated tables; smoke and durability suites reproducible in < 15 minutes.
52. 2–3 blog posts with data; demo video; upstream issues or PRs for bugs found in dependencies.
53. Optional: L7 (self-hosted Temporal vs Temporal Cloud).
