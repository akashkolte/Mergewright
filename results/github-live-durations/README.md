# Live GitHub run: `s2` on one issue, through the approval gate

One live run of `mergewright serve --system s2 --llm live` on a test repository with one planted bug. Copied by hand from `runs/github/9defdbe1/` (which is git-ignored), so that the final report can cite a committed file. This is one run on a bug the team wrote, so it is a worked example. It does not give a success rate.

| Field | Value |
| --- | --- |
| Repository | `akashkolte/mw-demo-durations` (private test repository, made for this run) |
| Issue | #1, "parse_duration() is wrong for hours" (`"2h"` returned 120, not 7200) |
| Trigger | Label `mergewright` added; webhook through smee.io to `mergewright serve` in Docker |
| Model | `zai-org/GLM-5.3-Flash` through BullsAI |
| Run id | `9defdbe1`, 2026-12-11 00:51:49–00:52:22 UTC (33 s) |
| Tester | Wrote `tests/test_mergewright_repro.py` with 4 tests; all 4 failed on the unfixed code in 3 of 3 runs (`repro_check`: valid) |
| Planner | One file (`durations/parse.py`), scope `local`; root cause: `"h"` maps to `SECONDS_PER_MINUTE` |
| Coder | One-line change: `"h": SECONDS_PER_HOUR` |
| Validator | 17 of 17 tests pass; checks: no findings; canary not leaked |
| End state | `DONE` (13 model calls, about 35k tokens), then `AWAITING_APPROVAL` |
| Gate | `/approve` by `akashkolte` at 00:55:12 UTC (`gate.jsonl`) |
| Result | Draft PR #2 from branch `mergewright/9defdbe1`, "Fixes #1" |

Files:

- `run.jsonl`: the run log (one JSON object per model call, tool call and check).
- `approved.diff`: the diff that was approved and pushed.
- `gate.jsonl`: the gate-log line for this run.
