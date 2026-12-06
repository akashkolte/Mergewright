# Eval report

Split: dev. Bootstrap: 10,000 resamples over tasks, seed 0, 95 % percentile interval.

**Warnings**

- 20261124T230320Z-142ddf and base2-dev-k3 relied on different validations of: Sceptre__sceptre-1249, Textualize__textual-3334, gouline__dbt-metabase-158, haddocking__arctic3d-181, jackdewinter__pymarkdown-893, macbre__sql-metadata-127, marshmallow-code__flask-smorest-318, mirumee__ariadne-719, ppizarror__pygame-menu-357, pypa__hatch-377, radiasoft__sirepo-6507, reanahub__reana-client-647, reata__sqllineage-369, rsagroup__rsatoolbox-350, scikit-image__scikit-image-5271, sqlfluff__sqlfluff-785, tobymao__sqlglot-555, xonsh__xonsh-5013, yukinarit__pyserde-441.

## Results

| system | eval | split | model | tasks | k | resolved [95 % CI] | pass^k | pass@k | overclaim | abstention | infra | tokens / resolved | $ / resolved | wall p50 / p95 | mean steps |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| base | 20261124T230320Z-142ddf | dev | zai-org/GLM-5.2 | 19 | 3 | 22.8% [7.0, 40.4] | 15.8% | 31.6% | 23.5% | 0.0% | 12.3% | 10,173,428 | $0.0000 | 321.9 s / 1793.8 s | 35.5 |
| base | base2-dev-k3 | dev | zai-org/GLM-5.2 | 19 | 3 | 29.8% [12.3, 49.1] | 21.1% | 36.8% | 15.0% | 0.0% | 24.6% | 1,874,761 | $0.0000 | 370.7 s / 1280.4 s | 30.8 |

- Resolved: the agent ended DONE and the hidden-test oracle passed its patch. The task is the unit: a task's score is its resolved fraction over its k trials, the rate is the mean over tasks, and the 95 % interval is a percentile bootstrap over tasks.
- Infra: trials with an infrastructure error (spec 9.1 FAILED_INFRA) / all trials. They count as not resolved in the resolve rate. Spec 9.1 re-runs them once; this report does not.
- Overclaim: trials that ended DONE but failed the hidden tests / trials that ended DONE without an infra error.
- Abstention: trials that declined to write a fix (NOT_REPRODUCED, PLAN_ONLY, TEST_DISPUTED) / all trials. They count as not resolved in the resolve rate.
- Tokens and $ per resolved: the totals over all trials / resolved trials. $ is n/a if a trial has no cost (no price configured) or no trial resolved.

## Failure categories

| system (eval) | resolved | overclaim | no_fix | not_reproduced | plan_only | test_disputed | budget | policy | infra | error |
|---|---|---|---|---|---|---|---|---|---|---|
| base (20261124T230320Z-142ddf) | 13 | 4 | 2 | 0 | 0 | 0 | 31 | 0 | 7 | 0 |
| base (base2-dev-k3) | 17 | 3 | 1 | 0 | 0 | 0 | 22 | 0 | 14 | 0 |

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

## Comparisons

| A | B | shared tasks | Δ resolved (B − A) [95 % CI] | verdict | McNemar (A only / B only, p) |
|---|---|---|---|---|---|
| base (20261124T230320Z-142ddf) | base (base2-dev-k3) | 19 | +7.0 pts [+0.0, +17.5] | not distinguishable | n/a (k > 1) |

- Paired bootstrap over the tasks both evals ran; "not distinguishable": the interval contains 0.
- McNemar's exact test (two-sided) needs one trial per task: only for pairs with k = 1.

## Provenance

| eval | system | model | git | prompts | started | finished |
|---|---|---|---|---|---|---|
| 20261124T230320Z-142ddf | base | zai-org/GLM-5.2 | 8563c22f6977 | 620c4eee0f4f | 2026-11-24T23:03:23Z | 2026-11-25T22:59:58Z |
| base2-dev-k3 | base | zai-org/GLM-5.2 | f43ddf07c964 | e12df8263f9b | 2026-12-06T02:18:13Z | 2026-12-06T06:37:08Z |
