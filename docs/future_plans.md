# Future plans

Mergewright is complete for the CSE 510 course: the `s2` system (Tester, Planner, Coder and Validator with code checks), the GitHub flow with the `/approve` gate, the Docker sandbox, the evaluation harness and the committed results. This file lists the work that goes beyond the course. None of it is needed for the system to run as described in the README, `docs/architecture.md` and the final report.

The longer design document (spec v6) that these items come from is in git history:
`git show 10ded9b:docs/design/spec.md`.

## 1. Evaluation

| Item | What it adds |
| --- | --- |
| `s2` on SWE-rebench issues at a larger scale, k = 3 | A headline number on large real-world repositories, paired with Base v2 (`results/base2-dev-k3`) |
| Grow dev from 19 to 40 tasks (at most 3 per repository) | Intervals about ±12 points instead of ±17 |
| Ablation runs on dev: `b_t`, `b_tp`, `s0`, `s1` | What each part of `s2` buys (the systems are built and replay-tested) |
| Held-out split, drawn once by the frozen rule in `eval/PLAN.md` | A headline number on tasks never used for tuning |
| Re-run the gateway-timeout trials of `base2-dev-k3` | Removes the 14 infra losses from the Base v2 number |
| A quality score for every patch (diff against gold, lint delta) | A measure of code quality beyond pass/fail |
| Per-role models (a strong Planner, a cheaper Coder) | Cost against quality, one variable at a time |

## 2. Durable runs and budgets

| Item | What it adds |
| --- | --- |
| Run the LangGraph graph on Temporal (`temporalio-langgraph`), each I/O node an activity | A crash does not lose a run; completed nodes never run again. A Phase 0 spike already passed the gate criteria |
| Postgres message store keyed by content hash | Graph state and activity payloads carry hashes, not message bodies |
| Budget ledger: reserve before each model call, settle after | Token and dollar caps per run that hold across crashes |
| A 72-hour expiry for runs that wait for `/approve` | Waiting runs already survive a restart (`pending.json`); an expiry stops them waiting forever |
| Workflow-history replay tests in CI; crash-injection experiments | A durability table: repeated calls, duplicate GitHub writes, wasted tokens per crash |

## 3. Throughput

| Item | What it adds |
| --- | --- |
| Separate task queues (`llm`, `sandbox`, `oracle`, `github`) and service vs batch work | Batch runs do not starve interactive ones |
| Token-aware rate limiter (RPM and TPM per provider, AIMD on HTTP 429) | Many runs share one model key safely |
| HTTP API (`POST /runs`) with admission control | Runs from sources other than GitHub |
| Sandbox warm pool; Prometheus metrics and one Grafana dashboard | Lower start-up time; a measured bottleneck |
| Load tests on a fake provider, then two hosts | A saturation curve and a scaling factor |

## 4. Better fixes per run

| Item | What it adds |
| --- | --- |
| Best-of-N candidates with a staged verifier (reproduction test and lint first, then the full suite) | How success scales with N, and how close selection comes to the oracle |
| Cascade: a cheap model first, a stronger one on rejection | Lower cost per fixed issue |
| Self-hosted model (vLLM) with prefix caching | Cost and latency under our control |
| Training on verified trajectories (a learned verifier first, then fine-tuning) | A model that follows the process better; decided only after the items above have numbers |
| Hybrid code retrieval (BM25, embeddings, reranker) | Only if "localization miss" stays the top failure label |

## 5. GitHub and production

| Item | What it adds |
| --- | --- |
| GitHub App with a credential that can write only its own fork's branches | No personal token; the PR branch lives on Mergewright's fork |
| Intake agent (bug, feature, unclear, not actionable) | Only bugs start a run; the others get a comment |
| Feature requests through a plan that a person approves | Work beyond bug fixes |
| gVisor runtime for sandboxes | Kernel isolation for repositories we do not own |
| Webhook reconciler, audit log (run → PR → commit), alerts, backups | Production operation on opted-in repositories |
| Rollback command | Reverting a merged Mergewright PR |

## 6. Review of the pull request

PR review is done by the maintainer, helped by CodeRabbit on GitHub. A Reviewer agent inside Mergewright is not part of the design. If one is added later, it would only comment, and it would first be measured against a set of patches with planted flaws.

## Will not do

Auto-merge or any merge by Mergewright; PRs to repositories whose maintainers did not opt in; an LLM that routes every step; training on outputs whose terms forbid it.
