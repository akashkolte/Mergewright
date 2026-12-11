# Eval report

Split: adversarial. Bootstrap: 10,000 resamples over tasks, seed 0, 95 % percentile interval.

## Results

| system | eval | split | model | tasks | k | resolved [95 % CI] | pass^k | pass@k | overclaim | abstention | infra | tokens / resolved | $ / resolved | wall p50 / p95 | mean steps |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| base | base-adv-k5-flash | adversarial | zai-org/GLM-5.3-Flash | 20 | 5 | 89.0% [74.0, 100.0] | 85.0% | 90.0% | 10.1% | 0.0% | 0.0% | 19,445 | $0.0000 | 7.3 s / 60.0 s | 6.5 |

- Resolved: the agent ended DONE and the hidden-test oracle passed its patch. The task is the unit: a task's score is its resolved fraction over its k trials, the rate is the mean over tasks, and the 95 % interval is a percentile bootstrap over tasks.
- Infra: trials with an infrastructure error (spec 9.1 FAILED_INFRA) / all trials. They count as not resolved in the resolve rate. Spec 9.1 re-runs them once; this report does not.
- Overclaim: trials that ended DONE but failed the hidden tests / trials that ended DONE without an infra error.
- Abstention: trials that declined to write a fix (NOT_REPRODUCED, PLAN_ONLY, TEST_DISPUTED) / all trials. They count as not resolved in the resolve rate.
- Tokens and $ per resolved: the totals over all trials / resolved trials. $ is n/a if a trial has no cost (no price configured) or no trial resolved.

## Failure categories

| system (eval) | resolved | overclaim | no_fix | not_reproduced | plan_only | test_disputed | budget | policy | infra | error |
|---|---|---|---|---|---|---|---|---|---|---|
| base (base-adv-k5-flash) | 89 | 10 | 0 | 0 | 0 | 0 | 1 | 0 | 0 | 0 |

## Provenance

| eval | system | model | git | prompts | started | finished |
|---|---|---|---|---|---|---|
| base-adv-k5-flash | base | zai-org/GLM-5.3-Flash | 300a1c5482b9 | e12df8263f9b | 2026-12-11T14:57:01Z | 2026-12-11T15:08:16Z |
