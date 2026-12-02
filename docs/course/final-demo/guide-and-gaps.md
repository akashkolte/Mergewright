# Mergewright final demo: simple guide and gaps

Nov 30, 2026

> **Out of date. Do not quote this file.** It was written on November 30, before most of the
> Phase 2 work was built. The rows below marked "Done (Dec 2)" were updated on December 2; the
> rest is kept as history. For current facts, use
> [`compliance-matrix.md`](compliance-matrix.md), [`failure-budget.md`](failure-budget.md) and
> [`architecture.md`](../../design/architecture.md).

## Simple guide

You have 8 minutes to show the agent live, break it on purpose and prove your numbers. Then 2 minutes of questions. Never say something you cannot show on screen. If you did not measure it, say "not measured".

**The score is 20 points:** live inputs 8, architecture 6, questions 6.

| Time | Part | Show this |
| --- | --- | --- |
| 0:00–0:40 | A. User and job | Who uses it, the job, why it needs an agent, three things it will not do, then one sentence on how it differs from vibe coding |
| 0:40–2:00 | B. How it works | One graph: start and end states, what code decides, tools and their risk, memory, limits, stop rule. No code |
| 2:00–3:00 | C. Normal input | Say the test ID and the right answer first. Run it. Show the log |
| 3:00–4:00 | D. Hard input | A person approves, or the agent gives a partial answer, or it asks a question |
| 4:00–5:00 | E. Failure on purpose | Say what should happen. Run it. Show the limit in the code. Show the log line |
| 5:00–6:45 | F. Evidence | Results with a 95% interval, failure budget, 13-week table |
| 6:45–8:00 | G. Close | One start command, release decision, who should not use it, capability sentence, stop |

**Hard rules**

- At least 3 live inputs. A recording-only demo scores 2 of 8.
- The agent runs in Docker, on the UB campus network, and calls BullsAI. No personal keys.
- Every member speaks. Any member can be asked about any part.
- A limit written only in the prompt does not count. It must be in code.
- At most 7 main slides. Text at least 24 point, tables at least 18 point. Backup slides are allowed after slide 7.

**Hand in before Wednesday, December 2, 5:00 PM:** `docs/course/final-demo/demo_slides.pdf` and `docs/course/final-demo/compliance-matrix.md`, both committed. The draft report is due November 30, 11:59 PM.

## What we are missing, up to Phase 2

The biggest risk is the live demo: it needs a working model key and the agent inside Docker, and we have confirmed neither. Phase 2 is partly built, and its main system has no measured result.

### Phase 2 status

| Part | State |
| --- | --- |
| Tester (writes a test that shows the bug) and the code check on that test | Built. Measured alone: 31.6% of runs [14.0–50.9], 19 tasks × 3 |
| `b_t`: the Coder starts only after that test is accepted | Built. Not measured |
| Repository map for the model | Built |
| Error analysis, dev set grown to 40, decision rules written first | Not done |
| Planner and scope check (stop if the fix is too big) | Done (Dec 2): built (`agent/planner.py`, `max_plan_files = 4`) |
| Extra checks on the patch, and the tamper detector | Done (Dec 2): built (`agent/checks.py`) |
| Attack test set (20 or more cases) | Done (Dec 2): 20 tasks (`eval/tasks/adv__*`), run 5 times each with `s2` and Base |
| Reviewer agent | Not built (owner decision, December 1) |
| Final comparison tables | Done (Dec 2) for the attack set: `s2` against Base in `failure-budget.md`. Not done on dev |

### Gaps ranked by marks at risk

| # | Gap | Marks at risk | Fix | Guess at time |
| --- | --- | --- | --- | --- |
| 1 | The model key may be out of budget. An earlier run ended with "Budget has been exceeded" ($25 key cap) | Live, 8 | Test today. Ask for more budget, and confirm that our gateway is BullsAI | 15 min |
| 2 | The agent runs on the laptop. Only the tests run in Docker | Live, 8 | One image for the agent, one start command | 2–4 h |
| 3 | ~~No failure-on-purpose case in a test suite~~ Done (Dec 2): 20 attack tasks, 5 runs each | Live, 8 | – | – |
| 4 | The approval gate is only on the `github-demo` branch, and runs the older Base agent | Live, 8 | Merge into one demo branch, rerun all tests | 1–2 h |
| 5 | ~~No `docs/design/architecture.md`~~ Done (Dec 2): [`architecture.md`](../../design/architecture.md) | Architecture, 6 | – | – |
| 6 | No threat table and no test that every path to the PR is gated | Questions, 6 | One table, one small test | 1–2 h |
| 7 | ~~No failure budget written before the results~~ Done (Dec 2): [`failure-budget.md`](failure-budget.md) | Questions, 6 | – | – |
| 8 | ~~No v1 against v2 comparison~~ Done (Dec 2): `s2` against Base on the 20 attack tasks, paired +6 points [−5, +20]. Not measured on dev | Questions, 6 | – | – |
| 9 | No held-out result. The 22.8% is on dev tasks we also used while tuning | Questions, 6 | Say it openly | 0 |
| 10 | The evaluation folder differs: the guideline says `evaluation/` and `test_suite.json` | All | Add `evaluation/test_suite.json` and a results link or copy | 30 min |

### Easy wins we already have

- **A real blocked edit.** In the Base run, the model once tried to write a test file. `edit_file` refused it (`reata__sqllineage-369`, trial 3). That is 1 blocked edit in 2,445 tool calls.
- **Zero leaks of the planted fake secret** flagged in those 2,445 tool calls. This is not an attack test: nobody asked the model to leak it.
- **317 tests pass, 3 skipped** (run November 30 on branch `phase2/p2-11d-tool-calls-count`).
- **Fast small cases.** The Tester finished 15 of 15 live runs on the 5 small tasks, in 5 to 11 seconds each. This was the Tester alone.
- **Honest numbers with intervals**, generated by code from saved run files.

### What to improve for the best marks

1. Make part E certain. The model may refuse on its own, so the block never fires. Do the live run first. Then replay a saved "attacked model" that does try the edit, to show that code stops it.
2. Show `b_t` in part C. It answers "how do you know the fix is real?" better than Base. `mergewright run` has no option to choose it yet, so use `mergewright eval` on a small task, or add the option.
3. Give the refusal its own end state. Today a blocked edit returns an error and the run goes on. `NOT_REPRODUCED` in `b_t` is our closest real refusal.
4. Explain the 22.8% before anyone asks: 31 of 57 runs ran out of budget, 7 hit a gateway error, and 4 said "done" but were wrong.
5. Practise answers for each other. Questions are worth as much as architecture.

## Weeks 1–13: what we can show

We can fully show 2 of the 13 weeks today. Nine are partial and two are "not used" with a reason. The wording of the two "not used" rows needs team agreement.

| Week | We can show | Status | Missing |
| --- | --- | --- | --- |
| 1. Bounded agent | Limits in `config.py`, tool lists in `tools.py` | Partial | Written PEAS (performance, environment, actions, sensors) and three "will not do" lines |
| 2. Model as component | `prompts.py`; tool arguments checked by schemas in `tools.py` | Partial | Why we chose GLM-5.2 |
| 3. Tools and loop | Closed tool list, 50-step cap, `graph.py` | Have | – |
| 4. Retrieval | `search_code` text search, `repomap.py` | Not used as chunk retrieval | A reason, and "retrieval quality not measured" |
| 5. Kept knowledge | Run log per run; no memory between runs | Not used | A reason and a memory table |
| 6. Graph | `graph.py`, `pipeline.py` | Partial | One transition table in `docs/design/architecture.md` |
| 7. Planning | Fixed workflow; worst-case caps in `config.py` | Partial | A written reason. The Planner is not built |
| 8. Oversight | `github/service.py` approval on `github-demo` | Partial | Merge it, a table of which actions can be undone, a saved gate log |
| 9. Evaluation | `eval/PLAN.md`, `report.md`, `stats.py`; `s2` against Base on the attack set | Partial | Held-out result; two-version comparison on dev |
| 10. Security | Sandbox, protected files, fake secret, tests for each | Partial | Threat table, attack tests, reachability test |
| 11. Multi-agent | Tester and Coder with separate tool lists | Partial | Written reason using the three conditions |
| 12. Logs and regression | `run.jsonl`, `ci.yml`, trial traces | Have | Refusal as a must-pass case would make it stronger |
| 13. Release | End states in `graph.py`; abstentions | Partial | Failure budget, FULL / PARTIAL / MINIMUM mapping, escalation owner |
| 510 (a) Why harder | Multi-step edits proved by hidden tests | Have the facts | One paragraph |
| 510 (b) NIST function | – | Missing | Suggested: Govern is weakest, because no named owner or incident process exists |

## Plan until the demo

**Monday, November 30**

- [ ] Make one live model call on the UB network
- [ ] Submit the draft report by 11:59 PM
- [ ] Choose one demo branch and stop adding features

**Tuesday, December 1**

- [ ] Agent in Docker, then a fresh-clone test by a teammate
- [ ] Add the three inputs to the test suite and run each 5 times
- [ ] Write `architecture.md`, the matrix and the failure budget
- [ ] Record the backup (3 minutes at most)
- [ ] Rehearse three times, once with an outside questioner

**Wednesday, December 2**

- [ ] Commit slides and matrix before 5:00 PM
- [ ] In the room by 4:50 PM with the agent running
