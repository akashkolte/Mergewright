# Live GitHub run: `s2` on a fix that is too big (`PLAN_ONLY`)

One live run of `mergewright serve --system s2 --llm live` on a test repository whose bug needs a change in five modules. Copied by hand from `runs/github/c33a12e0/` (which is git-ignored), so that the final report can cite a committed file. One run on a bug the team wrote: a worked example, not a rate.

| Field | Value |
| --- | --- |
| Repository | `akashkolte/mw-demo-shipping` (public test repository) |
| Issue | #1, "Every carrier overcharges: pounds are multiplied instead of divided" |
| The bug | Each of the five modules in `shipping/carriers/` computes `weight_lb * LB_PER_KG` instead of `weight_lb / LB_PER_KG`; there is no shared helper |
| Model | `zai-org/GLM-5.3-Flash` through BullsAI |
| Run id | `c33a12e0`, 2026-12-11 01:25:17–01:26:12 UTC (54 s), 12 model calls, about 75k tokens |
| Tester | Wrote `tests/test_mergewright_repro.py`; the reproduction check accepted it (`repro_check`: valid) |
| Planner | Found the root cause in all 5 modules and the one-line change. Its first `submit_plan` failed the `Plan` schema (field `new_module` missing); the error went back to the model and the second call was valid |
| Scope check | The Planner wrote `"scope": "local"`; the code counted 5 files and set `architectural` ("5 files, more than 4", `Limits.max_plan_files` = 4) |
| End state | `PLAN_ONLY`: the plan was posted as the issue comment; no code was written and no PR was opened |

Files:

- `run.jsonl`: the run log (one JSON object per model call, tool call and check).
