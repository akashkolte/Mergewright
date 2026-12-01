# Eval report

Split: dev. Bootstrap: 10,000 resamples over tasks, seed 0, 95 % percentile interval.

## Tester

| system (eval) | tasks | k | reproduced, 1st try [95 % CI] | reproduced [95 % CI] | file valid [95 % CI] | main test valid [95 % CI] |
|---|---|---|---|---|---|---|
| tester-only (20261130T033036Z-60c118) | 19 | 3 | 31.6% [14.0, 50.9] | 31.6% [14.0, 50.9] | 26.3% [10.5, 43.9] | 29.8% [12.3, 49.1] |

- Reproduced: the Tester's test failed on the unfixed code, 3 of 3 runs, because of the bug (the reproduction check). 1st try: without the one retry.
- Valid: reproduced, and it passes once the gold patch (the developers' fix) is applied. File: every test in the file passes; main test: the first one does.
- Each rate is the mean over tasks of a task's share of trials; the interval is a bootstrap over tasks, as for the resolve rate. A trial with an error counts as not reproduced.

## Reproduction check reasons

| system (eval) | none | ok |
|---|---|---|
| tester-only (20261130T033036Z-60c118) | 39 | 18 |

## Provenance

| eval | system | model | git | prompts | started | finished |
|---|---|---|---|---|---|---|
| 20261130T033036Z-60c118 | tester-only | zai-org/GLM-5.2 | b08a24e0c650 | 5ecf0ba80830 | 2026-11-30T03:30:36Z | 2026-11-30T05:38:23Z |
