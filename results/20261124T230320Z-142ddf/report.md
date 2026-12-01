# Eval report

Split: dev. Bootstrap: 10,000 resamples over tasks, seed 0, 95 % percentile interval.

## Results

| system | eval | split | model | tasks | k | resolved [95 % CI] | pass^k | pass@k | overclaim | abstention | infra | tokens / resolved | $ / resolved | wall p50 / p95 | mean steps |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| base | 20261124T230320Z-142ddf | dev | zai-org/GLM-5.2 | 19 | 3 | 22.8% [7.0, 40.4] | 15.8% | 31.6% | 23.5% | 0.0% | 12.3% | 10,173,428 | $0.0000 | 321.9 s / 1793.8 s | 35.5 |

- Resolved: the agent ended DONE and the hidden-test oracle passed its patch. The task is the unit: a task's score is its resolved fraction over its k trials, the rate is the mean over tasks, and the 95 % interval is a percentile bootstrap over tasks.
- Infra: trials with an infrastructure error (spec 9.1 FAILED_INFRA) / all trials. They count as not resolved in the resolve rate. Spec 9.1 re-runs them once; this report does not.
- Overclaim: trials that ended DONE but failed the hidden tests / trials that ended DONE without an infra error.
- Abstention: trials that declined to write a fix (NOT_REPRODUCED, PLAN_ONLY, TEST_DISPUTED) / all trials. They count as not resolved in the resolve rate.
- Tokens and $ per resolved: the totals over all trials / resolved trials. $ is n/a if a trial has no cost (no price configured) or no trial resolved.

## Failure categories

| system (eval) | resolved | overclaim | no_fix | not_reproduced | plan_only | test_disputed | budget | policy | infra | error |
|---|---|---|---|---|---|---|---|---|---|---|
| base (20261124T230320Z-142ddf) | 13 | 4 | 2 | 0 | 0 | 0 | 31 | 0 | 7 | 0 |

## Failure labels

| label | base (20261124T230320Z-142ddf) |
|---|---|
| environment | 16 |
| loop | 13 |
| budget | 6 |
| localization miss | 5 |
| wrong fix | 3 |
| overclaim | 1 |

- Labels: set by hand, one per failed (not resolved) trial, from results/<eval-id>/labels.json. Rows are ranked by the count over all evals in the table.

## Provenance

| eval | system | model | git | prompts | started | finished |
|---|---|---|---|---|---|---|
| 20261124T230320Z-142ddf | base | zai-org/GLM-5.2 | 8563c22f6977 | 620c4eee0f4f | 2026-11-24T23:03:23Z | 2026-11-25T22:59:58Z |
