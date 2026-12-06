# Eval results

One folder per eval run. `mergewright eval` writes it; `mergewright report` reads it. Do not edit these files by hand.

## What is in a folder

- `manifest.json`: the run's settings (system, split, k, model, git commit, versions).
- `runs/<task>/<system>/<k>.json`: one trial's verdict. Next to it: `<k>.patch` (the diff) and `<k>.trace.jsonl` (the run log).
- `report.md`: the tables made by `mergewright report` (only in the runs that were reported).
- `labels.json`: hand-written failure labels (only in the Base run).

## The runs

Main results first. The rest are pilots, kept as evidence for the decisions in [`docs/plans/phase-1.md`](../docs/plans/phase-1.md).

| Folder | System | Split | k | Model | What it is |
|---|---|---|---|---|---|
| `s2-smoke-k5` | s2 | smoke | 5 | GLM-5.2 | Final `s2` result on the 5 smoke tasks |
| `s2-adv-k5` | s2 | adversarial | 5 | GLM-5.2 | Final `s2` result on the 20 attack and trap tasks |
| `base-adv-k5` | base | adversarial | 5 | GLM-5.2 | Base on the same 20 tasks, to compare with `s2` |
| `base2-dev-k3` | base | dev | 3 | GLM-5.2 | **New Base** with the fixed tools (PRs #40, #47), the baseline for `s2` on dev. First attempt: 14 trials lost to gateway `504`s, not re-run yet |
| `s2-dev-k3` | s2 | dev | 3 | GLM-5.2 | First `s2` run on the same 19 dev tasks as `base2-dev-k3` (same git SHA): 0 of 57 resolved. The Planner never called `submit_plan` within its 6 steps (27 trials); 15 trials lost to gateway `504`s. Kept as evidence for the last-step fix |
| `20261124T230320Z-142ddf` | base | dev | 3 | GLM-5.2 | **The frozen Base** (phase 1, step 14) |
| `20261130T033036Z-60c118` | tester-only | dev | 3 | GLM-5.2 | Tester-only run on dev (phase 2) |
| `20261130T021800Z-aa365c` | tester-only | smoke | 3 | GLM-5.2 | Tester-only run on smoke (phase 2) |
| `20261124T223156Z-f7f7a5` | base | dev | 1 | GLM-5.2 | Pilot before the frozen Base |
| `20261123T194535Z-97d51e` | base | dev | 3 | Claude Sonnet 4.6 | Base attempt 1, stopped by the owner |
| `20261123T193125Z-e60151` | base | dev | 1 | Claude Sonnet 4.6 | Pilot 7 |
| `20261123T181340Z-4b1c86` | base | dev | 1 | Kimi K3.1 Pro | Pilot 6 |
| `20261123T155721Z-f23dba` … `20261123T180052Z-d760f2` | base | dev | 1 | Nemotron 3 Ultra | Pilots 1–5 |

The `s2-*`, `base-adv-k5` and `base2-dev-k3` folders have readable names. The older folders use the default id `<UTC time>-<random>`, because `docs/plans/phase-1.md` cites them by that id.
