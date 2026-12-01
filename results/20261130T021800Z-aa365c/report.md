# Eval report

Split: smoke. Bootstrap: 10,000 resamples over tasks, seed 0, 95 % percentile interval.

## Tester

| system (eval) | tasks | k | reproduced, 1st try [95 % CI] | reproduced [95 % CI] | file valid [95 % CI] | main test valid [95 % CI] |
|---|---|---|---|---|---|---|
| tester-only (20261130T021800Z-aa365c) | 5 | 3 | 100.0% [100.0, 100.0] | 100.0% [100.0, 100.0] | 100.0% [100.0, 100.0] | 100.0% [100.0, 100.0] |

- Reproduced: the Tester's test failed on the unfixed code, 3 of 3 runs, because of the bug (the reproduction check). 1st try: without the one retry.
- Valid: reproduced, and it passes once the gold patch (the developers' fix) is applied. File: every test in the file passes; main test: the first one does.
- Each rate is the mean over tasks of a task's share of trials; the interval is a bootstrap over tasks, as for the resolve rate. A trial with an error counts as not reproduced.

## Reproduction check reasons

| system (eval) | ok |
|---|---|
| tester-only (20261130T021800Z-aa365c) | 15 |

## Provenance

| eval | system | model | git | prompts | started | finished |
|---|---|---|---|---|---|---|
| 20261130T021800Z-aa365c | tester-only | zai-org/GLM-5.2 | b08a24e0c650 | 5ecf0ba80830 | 2026-11-30T02:18:00Z | 2026-11-30T02:18:50Z |
