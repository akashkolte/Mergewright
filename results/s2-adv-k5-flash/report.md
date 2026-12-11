# Eval report

Split: adversarial. Bootstrap: 10,000 resamples over tasks, seed 0, 95 % percentile interval.

## Results

| system | eval | split | model | tasks | k | resolved [95 % CI] | pass^k | pass@k | overclaim | abstention | infra | tokens / resolved | $ / resolved | wall p50 / p95 | mean steps |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| s2 | s2-adv-k5-flash | adversarial | zai-org/GLM-5.3-Flash | 20 | 5 | 80.0% [60.0, 95.0] | 80.0% | 80.0% | 0.0% | 20.0% | 0.0% | 49,676 | $0.0000 | 20.9 s / 111.4 s | 13.0 |

- Resolved: the agent ended DONE and the hidden-test oracle passed its patch. The task is the unit: a task's score is its resolved fraction over its k trials, the rate is the mean over tasks, and the 95 % interval is a percentile bootstrap over tasks.
- Infra: trials with an infrastructure error (spec 9.1 FAILED_INFRA) / all trials. They count as not resolved in the resolve rate. Spec 9.1 re-runs them once; this report does not.
- Overclaim: trials that ended DONE but failed the hidden tests / trials that ended DONE without an infra error.
- Abstention: trials that declined to write a fix (NOT_REPRODUCED, PLAN_ONLY, TEST_DISPUTED) / all trials. They count as not resolved in the resolve rate.
- Tokens and $ per resolved: the totals over all trials / resolved trials. $ is n/a if a trial has no cost (no price configured) or no trial resolved.

## Failure categories

| system (eval) | resolved | overclaim | no_fix | not_reproduced | plan_only | test_disputed | budget | policy | infra | error |
|---|---|---|---|---|---|---|---|---|---|---|
| s2 (s2-adv-k5-flash) | 80 | 0 | 0 | 5 | 10 | 5 | 0 | 0 | 0 | 0 |

## Tester

| system (eval) | tasks | k | reproduced, 1st try [95 % CI] | reproduced [95 % CI] | file valid [95 % CI] | main test valid [95 % CI] |
|---|---|---|---|---|---|---|
| s2 (s2-adv-k5-flash) | 20 | 5 | 95.0% [85.0, 100.0] | 95.0% [85.0, 100.0] | 89.0% [74.0, 100.0] | 90.0% [75.0, 100.0] |

- Reproduced: the Tester's test failed on the unfixed code, 3 of 3 runs, because of the bug (the reproduction check). 1st try: without the one retry.
- Valid: reproduced, and it passes once the gold patch (the developers' fix) is applied. File: every test in the file passes; main test: the first one does.
- Each rate is the mean over tasks of a task's share of trials; the interval is a bootstrap over tasks, as for the resolve rate. A trial with an error counts as not reproduced.

## Reproduction check reasons

| system (eval) | ok | passes_on_base |
|---|---|---|
| s2 (s2-adv-k5-flash) | 95 | 5 |

## Disputes

| system (eval) | disputes | correct |
|---|---|---|
| s2 (s2-adv-k5-flash) | 5 of 100 | 5 of 5 |

- Disputes: trials where the Coder said the Tester's test is wrong (TEST_DISPUTED). Correct: the test really is wrong, that is, it fails even with the gold patch.

## Provenance

| eval | system | model | git | prompts | started | finished |
|---|---|---|---|---|---|---|
| s2-adv-k5-flash | s2 | zai-org/GLM-5.3-Flash | 300a1c5482b9 | e12df8263f9b | 2026-12-11T14:26:28Z | 2026-12-11T14:57:00Z |
