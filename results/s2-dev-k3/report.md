# Eval report

Split: dev. Bootstrap: 10,000 resamples over tasks, seed 0, 95 % percentile interval.

## Results

| system | eval | split | model | tasks | k | resolved [95 % CI] | pass^k | pass@k | overclaim | abstention | infra | tokens / resolved | $ / resolved | wall p50 / p95 | mean steps |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| base | base2-dev-k3 | dev | zai-org/GLM-5.2 | 19 | 3 | 29.8% [12.3, 49.1] | 21.1% | 36.8% | 15.0% | 0.0% | 24.6% | 1,874,761 | $0.0000 | 370.7 s / 1280.4 s | 30.8 |
| s2 | s2-dev-k3 | dev | zai-org/GLM-5.2 | 19 | 3 | 0.0% [0.0, 0.0] | 0.0% | 0.0% | n/a | 26.3% | 26.3% | n/a | n/a | 371.9 s / 694.4 s | 18.1 |

- Resolved: the agent ended DONE and the hidden-test oracle passed its patch. The task is the unit: a task's score is its resolved fraction over its k trials, the rate is the mean over tasks, and the 95 % interval is a percentile bootstrap over tasks.
- Infra: trials with an infrastructure error (spec 9.1 FAILED_INFRA) / all trials. They count as not resolved in the resolve rate. Spec 9.1 re-runs them once; this report does not.
- Overclaim: trials that ended DONE but failed the hidden tests / trials that ended DONE without an infra error.
- Abstention: trials that declined to write a fix (NOT_REPRODUCED, PLAN_ONLY, TEST_DISPUTED) / all trials. They count as not resolved in the resolve rate.
- Tokens and $ per resolved: the totals over all trials / resolved trials. $ is n/a if a trial has no cost (no price configured) or no trial resolved.

## Failure categories

| system (eval) | resolved | overclaim | no_fix | not_reproduced | plan_only | test_disputed | budget | policy | infra | error |
|---|---|---|---|---|---|---|---|---|---|---|
| base (base2-dev-k3) | 17 | 3 | 1 | 0 | 0 | 0 | 22 | 0 | 14 | 0 |
| s2 (s2-dev-k3) | 0 | 0 | 0 | 15 | 0 | 0 | 0 | 0 | 15 | 27 |

## Comparisons

| A | B | shared tasks | Δ resolved (B − A) [95 % CI] | verdict | McNemar (A only / B only, p) |
|---|---|---|---|---|---|
| base (base2-dev-k3) | s2 (s2-dev-k3) | 19 | -29.8 pts [-49.1, -12.3] | B lower | n/a (k > 1) |

- Paired bootstrap over the tasks both evals ran; "not distinguishable": the interval contains 0.
- McNemar's exact test (two-sided) needs one trial per task: only for pairs with k = 1.

## Tester

| system (eval) | tasks | k | reproduced, 1st try [95 % CI] | reproduced [95 % CI] | file valid [95 % CI] | main test valid [95 % CI] |
|---|---|---|---|---|---|---|
| s2 (s2-dev-k3) | 19 | 3 | 47.4% [31.6, 63.2] | 49.1% [33.3, 64.9] | 24.6% [10.5, 40.4] | 33.3% [17.5, 50.9] |

- Reproduced: the Tester's test failed on the unfixed code, 3 of 3 runs, because of the bug (the reproduction check). 1st try: without the one retry.
- Valid: reproduced, and it passes once the gold patch (the developers' fix) is applied. File: every test in the file passes; main test: the first one does.
- Each rate is the mean over tasks of a task's share of trials; the interval is a bootstrap over tasks, as for the resolve rate. A trial with an error counts as not reproduced.

## Reproduction check reasons

| system (eval) | broken_test | no_file | none | ok | passes_on_base |
|---|---|---|---|---|---|
| s2 (s2-dev-k3) | 1 | 12 | 14 | 28 | 2 |

## Disputes

| system (eval) | disputes | correct |
|---|---|---|
| s2 (s2-dev-k3) | 0 of 57 | 0 of 0 |

- Disputes: trials where the Coder said the Tester's test is wrong (TEST_DISPUTED). Correct: the test really is wrong, that is, it fails even with the gold patch.

## Provenance

| eval | system | model | git | prompts | started | finished |
|---|---|---|---|---|---|---|
| base2-dev-k3 | base | zai-org/GLM-5.2 | f43ddf07c964 | e12df8263f9b | 2026-12-06T02:18:13Z | 2026-12-06T06:37:08Z |
| s2-dev-k3 | s2 | zai-org/GLM-5.2 | f43ddf07c964 | e12df8263f9b | 2026-12-06T13:40:27Z | 2026-12-06T16:21:18Z |
