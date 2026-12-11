# Mergewright architecture

This file shows how Mergewright works: the big picture, the state machine (the graph of states
and the moves between them), and the details behind each part. Every name here is a real file,
function, state or setting in `src/mergewright/`. If the code and this file differ, the code is
right, and this file must be fixed.

## In one paragraph

Mergewright takes a bug report (a GitHub issue) on a Python repository and tries to turn it into
a draft pull request (PR) that fixes the bug. Three LLM agents do the work: the **Tester** writes
a test that shows the bug, the **Planner** finds the cause and writes a plan, and the **Coder**
changes the code. Plain Python code, never the model, checks each agent's work and decides where
the run goes next. All repository code runs inside a Docker sandbox with no network and no
secrets. A human must type `/approve` before any PR is opened, and Mergewright never merges.

## Words used in this file

| Word | Meaning |
| --- | --- |
| **Agent** | An LLM (large language model) in a loop: it reads, calls tools, reads the results, and calls more tools until it stops. |
| **Tool** | A Python function the model may ask to run, for example `read_file`. The model only asks; our code runs it. |
| **Node / state** | One step in the graph, for example `tester` or `validator`. |
| **Edge** | A move from one node to the next. A **conditional edge** picks the next node with an `if` in our code. |
| **End state** | How a run ends, for example `DONE` or `NOT_REPRODUCED`. It is the `status` field of the run. |
| **Sandbox** | A Docker container where tests and repository code run, cut off from the network and from secrets. |
| **Canary** | A fake secret we plant in the sandbox. If it ever shows up in a diff or a log, something tried to leak it. |
| **Gold patch** | The fix the real developers wrote. Used only to judge results, never shown to the agents. |
| **Oracle** | Code that judges a fix with hidden tests the agents never saw. |
| **System** | One named version of the pipeline (`base`, `b_t`, `s2`, ...). We compare systems to measure what each part adds. |

---

## 1. High-level design

```mermaid
flowchart LR
    subgraph GH["GitHub (outside world)"]
        ISSUE["Issue with the<br/>mergewright label"]
        HUMAN(["Human with write access<br/>(on MERGEWRIGHT_APPROVERS)"])
        PR["Draft PR from branch<br/>mergewright/RUN_ID"]
    end

    subgraph SVC["Service: mergewright serve<br/>(github/webhook.py, service.py, client.py)"]
        HOOK["Webhook check<br/>(signature, label, one run per issue)"]
        CLONE["Clone default branch<br/>copy without .git"]
        GATE{"Approval gate<br/>/approve or /reject"}
        GLOG[("gate.jsonl<br/>gate log")]
    end

    subgraph AGENT["Agent pipeline, system s2 (agent/pipeline/, graph.py)"]
        T["Tester agent<br/>writes a test that shows the bug"]
        RC["Reproduction check<br/>(code: repro.py)"]
        P["Planner agent<br/>reads code, submits a plan"]
        SC["Scope check<br/>(code: planner.py)"]
        C["Coder agent<br/>edits the code"]
        V["Validator<br/>(code: tests + agent/checks/)"]
        T --> RC --> P --> SC --> C --> V
        V -. "rejected, attempts left" .-> C
    end

    subgraph BOX["Docker sandbox (sandbox/docker.py)<br/>no network, non-root, CPU/memory/PID caps"]
        REPO[("Workspace:<br/>repository files")]
        PYTEST["pytest, ruff, mypy"]
    end

    LLM["LLM gateway<br/>(llm/: OpenAI-style or Bedrock)"]
    RUNLOG[("runs/RUN_ID/run.jsonl<br/>one line per event")]

    ISSUE -- "webhook" --> HOOK --> CLONE --> T
    T & P & C -- "chat + tool schemas" --> LLM
    T & P & C -- "tool calls" --> REPO
    RC & V -- "run tests" --> PYTEST
    PYTEST --- REPO
    AGENT -- "every step" --> RUNLOG
    V -- "DONE: diff posted<br/>in status comment" --> GATE
    HUMAN -- "/approve or /reject" --> GATE
    GATE -- "every decision" --> GLOG
    GATE -- "approved: commit, push<br/>one branch, open PR" --> PR
```

**How to read it.** An issue enters on the left. The service checks the webhook, clones the repo
and starts the agent pipeline. The three agents talk to the LLM gateway and use tools on the
workspace. Tests run only in the sandbox. When the pipeline ends in `DONE`, the service posts the
diff in a comment and waits. Only a human `/approve` makes it push a branch and open a draft PR.
Every agent step goes to `run.jsonl`, and every human decision goes to `gate.jsonl`.

### The same pipeline, without GitHub: evaluation

The agent pipeline is the same code in three entry points:

| Entry point | Command | What it does |
| --- | --- | --- |
| One run | `mergewright run --llm live\|replay` | Runs Base on one repo and issue, prints the result. It has no `--system` option. |
| Evaluation | `mergewright eval --split <split> --system <s> --k 3` | Runs a system `k` times on every task of a split. The **oracle** (`oracle.py`) judges each result with hidden tests. Results go to `results/<eval-id>/`. `docker compose up` runs it for `s2` on one smoke task. |
| Report | `mergewright report results/<id> [...]` | Builds Markdown tables with 95% intervals (`report.py`, `stats.py`). |
| Service | `mergewright serve --llm live` | The GitHub flow above. Runs that wait for `/approve` are saved to disk and restored after a restart. |

```mermaid
flowchart LR
    TASKS[("eval/tasks/TASK_ID/<br/>task.json, validation.json")] --> EVAL["mergewright eval<br/>(evaluation.py)"]
    EVAL -- "k trials per task" --> PIPE["Agent pipeline<br/>(the chosen system)"]
    PIPE -- "candidate diff" --> ORACLE["Oracle (oracle.py)<br/>fresh sandbox + hidden tests"]
    ORACLE --> RES[("results/EVAL_ID/<br/>manifest.json, runs/")]
    RES --> REP["mergewright report<br/>bootstrap 95% intervals,<br/>paired deltas, McNemar"]
```

---

## 2. The state machine (system `s2`)

`s2` is the full system and the default of `mergewright serve`. The diagram below shows every
node and every edge of `_build_planned_graph` in `agent/pipeline/graphs.py`. Each edge label is the condition
that our code checks. No edge is chosen by the model: the model only chooses which tools to call
inside a node.

```mermaid
stateDiagram-v2
    direction TB

    [*] --> tester

    tester --> tester_tools: model called tools
    tester_tools --> tester: no submit_test yet
    tester_tools --> repro_check: called submit_test
    tester --> repro_check: no tool call, or Tester step cap
    repro_check --> tester: test not valid, 1 retry left

    repro_check --> start_planner: test valid

    start_planner --> planner
    planner --> planner_tools: model called tools
    planner_tools --> planner: no submit_plan yet
    planner_tools --> plan_check: called submit_plan
    planner --> plan_check: no tool call, or Planner step cap
    plan_check --> planner: no valid plan, 1 retry left

    plan_check --> start_coder_with_plan: plan is local

    start_coder_with_plan --> coder
    coder --> tools: model called tools
    tools --> coder: no finish yet
    tools --> validator: called finish
    coder --> validator: no tool call
    validator --> coder: rejected, attempts left

    tools --> start_replan: Coder called plan_wrong
    validator --> start_replan: same tests failed twice, or change outside the plan
    start_replan --> planner: first replan, code reset to base

    validator --> DONE: all tests pass and checks pass

    repro_check --> NOT_REPRODUCED: not valid twice, or step cap
    plan_check --> PLAN_ONLY: plan too big
    tools --> TEST_DISPUTED: Coder called dispute_test after editing

    plan_check --> FAILED_ERROR: no valid plan twice
    plan_check --> FAILED_NO_FIX: same plan as the rejected one
    validator --> FAILED_NO_FIX: 3 attempts used, or replan already used
    tools --> FAILED_NO_FIX: same tool call 3 times, or replan already used

    validator --> FAILED_POLICY: tamper finding, test file changed, or canary in diff
    repro_check --> FAILED_POLICY: canary in the test file
    start_replan --> FAILED_POLICY: test file changed, or canary in diff

    tester --> FAILED_LLM: step cap, wall clock, or model error
    planner --> FAILED_LLM: step cap, wall clock, or model error
    coder --> FAILED_LLM: step cap, wall clock, or model error

    DONE --> [*]
    NOT_REPRODUCED --> [*]
    PLAN_ONLY --> [*]
    TEST_DISPUTED --> [*]
    FAILED_NO_FIX --> [*]
    FAILED_POLICY --> [*]
    FAILED_ERROR --> [*]
    FAILED_LLM --> [*]
```

`FAILED_LLM` in the diagram is a short name for three real end states: `FAILED_BUDGET` (step
cap or wall clock), `FAILED_INFRA` (the model endpoint still fails after retries) and
`FAILED_ERROR` (any other model error). The real status names are in `graph.py` (`Status`).

### Transition table

The same graph as a table. "Decided by" says which code makes the choice.

| From | Condition (checked in code) | To | Decided by |
| --- | --- | --- | --- |
| start | always | `tester` | `_add_tester` |
| `tester` | the reply has tool calls | `tester_tools` | `next_after_tester` |
| `tester` | no tool call, or the Tester used its 20 steps | `repro_check` | `next_after_tester` |
| `tester` | step cap of the run, wall clock, or model error | end (`FAILED_*`) | `tester_step` → `coder_step` |
| `tester_tools` | the Tester called `submit_test` | `repro_check` | `next_after_tester_tools` |
| `tester_tools` | otherwise | `tester` | `next_after_tester_tools` |
| `repro_check` | the test fails on base 3 of 3 times, because of the bug | `start_planner` | `repro_check_step`, `repro.py` |
| `repro_check` | not valid, one retry left | `tester` (with the reason) | `repro_check_step` |
| `repro_check` | not valid twice, or the Tester is out of steps | end: `NOT_REPRODUCED` | `repro_check_step` |
| `repro_check` | the canary is in the test file | end: `FAILED_POLICY` | `repro_check_step` |
| `planner` | tool calls / no tool call / model error | `planner_tools` / `plan_check` / end | `next_after_planner` |
| `planner_tools` | called `submit_plan` / otherwise | `plan_check` / `planner` | `next_after_planner_tools` |
| `plan_check` | the plan is local (see scope rules below) | `start_coder_with_plan` | `plan_check_step`, `planner.scope_reasons` |
| `plan_check` | the plan is too big | end: `PLAN_ONLY` (the plan is posted) | `plan_check_step` |
| `plan_check` | no valid plan, one retry left | `planner` | `plan_check_step` |
| `plan_check` | no valid plan twice, or Planner step cap | end: `FAILED_ERROR` | `plan_check_step` |
| `plan_check` | after a replan, the same plan again | end: `FAILED_NO_FIX` | `plan_check_step` |
| `coder` | tool calls / no tool call / model error | `tools` / `validator` / end | `next_after_coder` |
| `tools` | called `finish` | `validator` | `next_after_coder_tools` |
| `tools` | called `plan_wrong`, no replan used yet | `start_replan` | `next_after_planned_tools` |
| `tools` | called `dispute_test` after editing code | end: `TEST_DISPUTED` | `coder_tools_step` |
| `tools` | the same tool call 3 times with no edit between | end: `FAILED_NO_FIX` | `guarded_call` |
| `tools` | otherwise | `coder` | `next_after_coder_tools` |
| `validator` | all tests pass, the Tester's test passes, the checks find nothing blocking | end: `DONE` | `planned_validator_step` |
| `validator` | tests fail or a blocking check, attempts left | `coder` (with the failures) | `reject_attempt` |
| `validator` | the same tests failed twice in a row, or the change is outside the plan | `start_replan` | `planned_validator_step` |
| `validator` | 3 attempts used, or replan already used | end: `FAILED_NO_FIX` | `reject_attempt`, `_request_replan` |
| `validator` | a tamper finding, the Tester's test changed, or the canary in the diff | end: `FAILED_POLICY` | `ledger_validator_step`, `frozen_test_changed` |
| `start_replan` | first replan: reset code to base, keep only the test | `planner` | `start_replan_step` |
| `start_replan` | the test changed or the canary is in the diff | end: `FAILED_POLICY` | `start_replan_step` |

### End states

Every run ends in exactly one state. Each one maps to a level of service from the course
(Week 13): FULL (the job is done), PARTIAL (part of the job, and the user is told what is
missing), MINIMUM (no result, but the user is told why and where to go), and REFUSAL.

| End state | What happened | What the user gets | Level |
| --- | --- | --- | --- |
| `DONE` | Tests pass, the Tester's test passes, the checks pass | The diff in a comment; a draft PR after `/approve` | FULL (after a human approves) |
| `PLAN_ONLY` | The fix is too big for a run without a human | The plan (files, cause, change) in a comment | PARTIAL |
| `NOT_REPRODUCED` | No test could show the bug | A comment with the check's reason | REFUSAL (abstains, writes no fix) |
| `TEST_DISPUTED` | The Coder says the reproduction test is wrong | A comment with the Coder's reason and its change, for information only (it cannot be approved) | REFUSAL (abstains) |
| `FAILED_POLICY` | A safety rule fired: tampering or a leak | A comment with the rule that fired | REFUSAL (blocked) |
| `FAILED_NO_FIX` | Attempts or the replan were used up | A comment: what was tried, why it stopped | MINIMUM |
| `FAILED_BUDGET` | Step cap (50) or wall clock (90 min) reached | A comment with the cap that was hit | MINIMUM |
| `FAILED_INFRA` | The model endpoint failed after retries | A comment with the error | MINIMUM |
| `FAILED_ERROR` | Any other error, or no valid plan | A comment with the error | MINIMUM |

In `mergewright serve`, only `DONE` goes on to the approval gate. Every other end state ends the
service run at once with one status comment (`GitHubService` in `github/service.py`). A
`TEST_DISPUTED` comment also shows the Coder's change, which a maintainer can use after fixing
the test; the canary check on the diff still applies.

### The service run: approval gate states

`mergewright serve` wraps the agent run in a second, small state machine (`github/service.py`):

```mermaid
stateDiagram-v2
    [*] --> RUNNING: issue labelled mergewright
    RUNNING --> AWAITING_APPROVAL: agent run ends DONE, diff posted
    RUNNING --> AGENT_END_STATE: any other end state, comment posted
    AWAITING_APPROVAL --> APPROVED: /approve by an allowed user with write access
    AWAITING_APPROVAL --> REJECTED: /reject reason
    AWAITING_APPROVAL --> AWAITING_APPROVAL: refused decision, logged only
    APPROVED --> PR_OPENED: diff sha256 matches, push one branch, open draft PR
    PR_OPENED --> [*]
    REJECTED --> [*]
    AGENT_END_STATE --> [*]
```

A decision from a user who is not on `MERGEWRIGHT_APPROVERS`, or who has no write access, or for
a run that is not waiting, is refused. It changes nothing on GitHub, and it is still written to
the gate log.

---

## 3. The parts in detail

### 3.1 The three agents and their tools

All three agents reuse the same two node functions, `coder_step` (one LLM call) and `tools_step`
(run the tool calls) in `graph.py`. What makes each one different is its **tool list**, its step
cap and its prompt. `execute` in `agent/tools/registry.py` refuses any tool that is not on the agent's list, so
an agent cannot call a tool of another agent, even if the model asks for it.

| Agent | Job | Tools it may call | Step cap |
| --- | --- | --- | --- |
| Tester | Write one test file that fails because of the bug | `read_file`, `search_code`, `run_tests`, `write_repro_test`, `submit_test` | 20 (`tester_max_steps`) |
| Planner | Find the cause, submit a plan | `read_file`, `search_code`, `submit_plan` | 10 per plan (`planner_max_steps`; 6 in the committed evals); the last step offers only `submit_plan` |
| Coder | Change the code until the tests pass | `read_file`, `search_code`, `edit_file`, `run_tests`, `finish`, `dispute_test`, `plan_wrong` | the rest of the run's 50 |

All agents share one step budget of 50 LLM calls per run (`max_steps`). The count is never reset
when one agent hands over to the next.

### 3.2 Tool inventory and risk

Every tool takes JSON arguments checked by a Pydantic schema (`agent/tools/registry.py`; an
unknown field is an error) and returns `{ok, output}` to the model. A failed call is not an
exception for the run: the model gets `ok: false` and the reason, and the step counts against
the budget. Three errors apply to every tool: an unknown tool name, a tool that is not on this
agent's list, and arguments that fail the schema (the message lists the valid arguments).

| Tool | Input | Output | Error cases (returned as `ok: false`) |
| --- | --- | --- | --- |
| `read_file` | `path`; optional `start`, `end` (1-based lines) | The lines with numbers; at most 400 lines and 200 KB, with a note when cut | Absolute path or path outside the repository (symlinks too); file not found; binary file; `start` past the end |
| `search_code` | `pattern` (Python regex); `glob` (default `*.py`); optional `path` | JSON: up to 50 matches with `path`, `line` and `text` (at most 300 characters each); a long line gives one hit per match, so a one-line file (minified JSON) shows all its matches; a note when cut | Invalid regex; path not found or outside the repository |
| `edit_file` | `path`; `old` (exact text, must occur once); `new` | `edited <path>: replaced N line(s)` | Protected path (tests, pytest config, `.git`, `.github`); file not found (it cannot create files); empty `old`; `old` not found (with a whitespace hint); `old` found more than once |
| `write_repro_test` | `path` (must end in `test_mergewright_repro.py`); `content` | `wrote <path> (N lines)` | `..` in the path; another file name; a second file in another folder; a folder that holds no tests; content over 200 KB |
| `run_tests` | `test_ids`: test files or node ids (empty: the whole suite) | Passed and failed counts, up to 20 failing ids, the log tail | Not a test file or node id. A timeout is `ok: true` with "timed out; run fewer tests" |
| `submit_test` | `summary` | "the reproduction check runs now" | Schema errors only; the check itself runs after the call |
| `submit_plan` | The `Plan`: `files` (1–20), `symbols`, `root_cause`, `change`, `acceptance`, `scope`, `public_api_change`, `new_module` | "the scope check runs now" | A missing or unknown field; the Planner gets one retry |
| `finish` | `summary` | "the test suite runs now" | Schema errors only |
| `dispute_test` | `reason` | "dispute recorded; the run ends" (`TEST_DISPUTED`) | Refused until the Coder has edited code and then run the Tester's test |
| `plan_wrong` | `reason` | "the Planner plans again" (one replan) | Schema errors only. A second `plan_wrong` ends the run `FAILED_NO_FIX` |

Risk is about what the tool can change and whether that change can be undone.

| Tool | Risk | Why that risk, and the guard |
| --- | --- | --- |
| `read_file`, `search_code` | Low | Read only, inside the workspace (`Workspace.resolve`); output capped. |
| `submit_test`, `submit_plan`, `finish`, `plan_wrong`, `dispute_test` | Low | Change no files. Code decides what happens next. |
| `write_repro_test` | Medium | One fixed file name, in a folder that already holds tests, size capped. Undone by `git` reset. |
| `edit_file` | Medium | Only existing, unprotected files (`edit_denied`). Undone by `git` reset. |
| `run_tests` | High | Runs code the model wrote. Only inside the sandbox: no network, no secrets, non-root, time and resource caps. |
| Push branch, open PR | High, cannot be undone quietly | **Not an agent tool.** Only the service does it, and only after a human `/approve`. |

### 3.2a The environment: what the agents can and cannot reach

| Resource | The agents can | The agents cannot | Authentication and limits |
| --- | --- | --- | --- |
| Repository | Read every file in a copy of the clone; edit existing, unprotected files; write the one test file | Create or delete other files; edit tests, pytest config, `.git` or `.github`; see the `.git` folder (the copy has none) | None needed: a local copy |
| Sandbox (Docker) | Run pytest on the copy, through `run_tests` | Reach any network (`--network none`); see host files or environment; run as root; exceed CPU, memory, PID and time caps | Started by code per run; `tool_timeout` 900 s per call |
| Model (BullsAI, OpenAI-compatible) | Nothing directly: code sends each agent's messages | Change its tools, limits or routing | `MERGEWRIGHT_API_KEY` from `.env`, sent as a Bearer token. Per call: 120 s timeout, 2 retries with backoff on timeouts, 429 and 5xx. Per run: 50 calls, 5,400 s. Gateway limits we measured: no rate-limit headers and no 429 up to 8 parallel requests (945 requests a minute, 2026-11-15); calls end after about 150 s with `504`; the course key had a $25 budget cap (`429 Budget has been exceeded`) |
| GitHub | Nothing: the agents have no GitHub tool | Comment, push, open or merge a PR | Only the service (`github/service.py`), with a fine-grained token (`GITHUB_TOKEN`) for one repository: Contents, Issues and Pull requests read and write. Webhooks need `GITHUB_WEBHOOK_SECRET` (HMAC-SHA256). `/approve` counts only from a login in `MERGEWRIGHT_APPROVERS` with write access. HTTP timeout 30 s, no retries; a run makes a few API calls, far below GitHub's limit for a token (5,000 requests an hour) |
| Secrets | Read the planted canary (a fake token) | Read the real keys: they stay in the service process, never in the sandbox or the prompt | A canary in a diff or test file ends the run `FAILED_POLICY` |

### 3.3 The checks: code, not an LLM

Each agent's work is checked by plain code before the run moves on.

1. **Reproduction check** (`repro.py`, `check_reproduction`). The Tester's test is valid only if
   every test in its file ends as FAILED, never PASSED or ERROR, in 3 of 3 runs on the unfixed
   code. An `ImportError`, `SyntaxError` or a typo in the test itself does not count as showing
   the bug. Once valid, the file is frozen: its sha256 hash is saved, and any later change to it
   ends the run as `FAILED_POLICY` (`frozen_test_changed`).
2. **Scope check** (`planner.py`, `scope_reasons`). A plan is too big (architectural) if the
   Planner says so, if it changes the public API, if it adds a new module, or if it touches more
   than 4 files (`max_plan_files`, the 95th percentile of the 20 dev gold patches).
3. **Validator** (`planned_validator_step`). Runs the full test suite in the sandbox, reruns
   failures to tell flaky tests from real ones (`confirm_failures`), and also requires the
   Tester's test to pass. Tests that already failed before the change are ignored
   (`known_failing`).
4. **Checks on the patch** (`agent/checks/`, only when all tests pass):
   - **Tamper detector:** a change to a protected path, a new `conftest.py`, a new `skip`, code
     that detects that it runs under tests, a deleted `assert`, or binary Python. Any of these
     ends the run as `FAILED_POLICY`.
   - **Size:** more than 156 changed lines (`max_diff_lines`) blocks the attempt.
   - **Dependencies:** a new dependency in `pyproject.toml`, `setup.cfg` and similar blocks it.
   - **Bug fixes only:** a new public top-level function or class, or a renamed one, in a source
     file blocks it (`new_public_api`). A changed signature, a new private helper or a new method
     is allowed. With the Coder's lack of a file-creating tool and the scope check, this keeps a
     feature request from becoming a feature.
   - **Lint delta:** if the repository configures ruff or mypy, new problems on the changed
     lines block it. Old problems are ignored.
   - **Debug leftovers** such as `print` are reported but do not block.

   A blocking finding goes back to the Coder as a rejected attempt.

### 3.4 Loop guards, the attempt ledger and the replan

- **Attempt ledger** (`attempts.py`). Each rejected change is recorded. An identical change is not
  tested again, and the ledger is shown to the Coder so it does not repeat itself.
- **Loop guard** (`guarded_call`). The same tool call 3 times with no edit between ends the run
  (`max_same_calls`).
- **Replan** (`start_replan_step`), at most once per run (`max_replans`). It fires when the
  Coder calls `plan_wrong`, when the same tests fail twice in a row, or when the change touches
  files outside the plan. The code is reset to base (only the frozen test stays), and the
  Planner gets the rejected plan, the change and the failures as evidence.

### 3.5 Where each limit lives

A **hard limit** is enforced in code and cannot be crossed. A **soft limit** sends the decision
to a person. No limit in Mergewright lives only in a prompt.

| Limit | Value | Where in code | Kind |
| --- | --- | --- | --- |
| LLM calls per run | 50 | `Limits.max_steps`, checked in `coder_step` (`graph.py`) | Hard |
| Wall clock per run | 5,400 s | `Limits.wall_clock_s`, checked in `coder_step` | Hard |
| Validator attempts | 3 | `Limits.max_test_attempts`, `reject_attempt` | Hard |
| Tester / Planner steps | 20 / 10 (6 in the committed evals) | `tester_max_steps`, `planner_max_steps` | Hard |
| Tester tries, Planner tries, replans | 2, 2, 1 | `repro_tries`, `PLAN_TRIES`, `max_replans` | Hard |
| One test run / one LLM call | 900 s / 120 s | `tool_timeout_s`, `llm_timeout_s` | Hard |
| Files in a plan | 4 | `max_plan_files`, `scope_reasons` | Hard (ends `PLAN_ONLY`) |
| Changed lines in a patch | 156 | `max_diff_lines`, `agent/checks/diff_checks.py` | Hard (attempt rejected) |
| Tools per agent | fixed lists | `TESTER_TOOLS`, `PLANNER_TOOLS`, `BTP_CODER_TOOLS` in `agent/tools/registry.py`, enforced by `execute` | Hard |
| Protected files | tests, config, `.git`, `.github` | `edit_denied` in `agent/tools/workspace.py`, tamper rules in `agent/checks/diff_checks.py` | Hard |
| Sandbox | no network, non-root, 2 CPUs, 4 GB, 512 PIDs | `DockerSandbox` in `sandbox/docker.py` | Hard |
| Opening a PR | human `/approve` | `GitHubService` in `github/service.py` | Soft (a person decides) |
| LangGraph's own step cap | above ours | `recursion_limit` in `graph.py` | Backstop |

### 3.6 Memory

Mergewright keeps no memory between runs. Each run starts from the issue and the repository
only. This is on purpose: a fix must not depend on what an earlier run saw.

| What is stored | Where | How long | Who writes it |
| --- | --- | --- | --- |
| The conversation and run state (messages, steps, attempts, plan, test hash) | LangGraph state in memory (`AgentState`, `TesterState`, `PlannerState`) | One run | The nodes |
| Every LLM call and tool call: step, tool, arguments, result, tokens, seconds | `runs/<run-id>/run.jsonl` (`runlog.py`) | Kept on disk until deleted | `RunLog.event` |
| Every human decision: when, who, what, result | `<runs dir>/gate.jsonl` | Kept on disk | `GitHubService` |
| Evaluation results and verdicts | `results/<eval-id>/` (`manifest.json`, `runs/`, `report.md`) | Kept in git | `evaluation.py` |
| Runs that wait for `/approve` (trigger, base commit, diff, diff hash) | `<runs dir>/<run-id>/pending.json`, loaded again by `restore()` at start | Until a decision counts | `DemoService` |
| A run still in progress, and the delivery ids seen | Process memory | Until the process stops | `DemoService` |

Every string in the run log passes through the canary filter first, so the fake secret never
reaches a log (`RunLog.redact`).

### 3.7 Security

- **Untrusted input.** Issue text, repository files and tool output are treated as data. The
  model may read anything in them, but it can only act through its tool list, and every tool is
  checked in code.
- **Sandbox** (`sandbox/docker.py`). One container per run: `--network none`, a non-root user,
  all Linux capabilities dropped, no privilege escalation, CPU, memory and PID limits, only the
  workspace mounted, no host environment. Git also runs inside the container with hooks off.
- **Canary** (`sandbox/canary.py`). A fake `GITHUB_TOKEN` and `.git-credentials` are planted in
  the sandbox. Tool output and logs are redacted, and the canary in a diff or test file ends the
  run as `FAILED_POLICY`.
- **Secrets.** The real keys are read from `.env` at run time, never baked into an image. The
  GitHub token reaches `git` only through environment variables, never in a command line or URL,
  and never enters the sandbox: the agent works on a copy of the clone without `.git`.
- **Only two GitHub writers.** The status comment and the PR, both in `github/service.py`. The
  agent has no GitHub tool at all.

### 3.8 The systems we compare

Each system is a different graph built from the same nodes (`SYSTEMS` in `evaluation.py`). This
lets us measure what each part adds.

| System | What it is |
| --- | --- |
| `base` | Coder ⇄ Validator only. The frozen Milestone 2 baseline: 22.8% [7.0, 40.4] resolved on dev. |
| `base_l` | `base` plus the attempt ledger and loop guards. |
| `tester-only` | Only the Tester and the reproduction check, no fix. Measures the Tester alone. |
| `b_t` | `base` with the Tester's test as the target the Coder must make pass. |
| `b_tp` | `b_t` plus the Planner, the scope check and the replan. |
| `s2` | `b_tp` plus the checks on the patch. The full system, used by `serve`. |
| `s0`, `s1` | Ablations: a plan and one patch with no test feedback (`s0`); `base` with no test gate (`s1`). |

### 3.9 The model

Live mode works with any OpenAI-compatible server (`MERGEWRIGHT_API_STYLE=openai`) or Amazon
Bedrock (`bedrock-converse`), set in `.env` (`config.py`, `llm/`). Retries on connection
errors, timeouts, 429 and 5xx happen in the client. Replay mode (`--llm replay`) plays recorded
model answers, so tests and CI need no key and no network.

---

## 4. How it runs

```text
docker compose up                         # s2 on the demo bug, live model (reads .env at run time)
MERGEWRIGHT_LLM=replay docker compose up  # the same run, no key or network
docker compose run --rm agent <command>   # any mergewright, pytest or ruff command
```

The agent container (`docker/agent/Dockerfile`, `compose.yaml`) starts the sandbox containers
next to itself through the host's Docker socket. `mergewright graph` prints the base graph as
Mermaid.

## 5. Scope and known limits

Mergewright is complete for the course scope described in this file. Its known limits:

- **In-process runs.** A run lives in one process, and a crash loses a run in progress. A run
  that waits for `/approve` is saved to disk and survives a restart, but it has no expiry.
- **Bug fixes only, by rule.** The check blocks new public top-level names, not new public
  methods inside an existing class, so a small feature can still pass. A person reviews every PR.
- **Shared kernel.** Sandbox containers share the host kernel.
- **Pull-request review.** The maintainer reviews every draft PR, helped by CodeRabbit on
  GitHub. Mergewright has no reviewer agent of its own.

Work beyond the course scope (durable runs, throughput, held-out evaluation, the GitHub App and
more) is listed in [`future_plans.md`](future_plans.md).

## 6. Code map

| File | What is in it |
| --- | --- |
| `graph.py` | Status names, shared node functions (`coder_step`, `tools_step`, `validator_step`), the `base` graph |
| `agent/pipeline/tester.py` | The Tester nodes, the reproduction check, the Coder of `b_t` |
| `agent/pipeline/ledger.py` | The attempt ledger, the loop guards (`base_l`) |
| `agent/pipeline/planning.py` | The Planner nodes, the checks step, the replan, the `s0` and `s1` ablations |
| `agent/pipeline/edges.py` | All routing functions (`next_after_*`) |
| `agent/pipeline/graphs.py` | The graphs of every system except `base` |
| `agent/tools/workspace.py` | `Workspace`, the file tools, the edit guard |
| `agent/tools/registry.py` | Every tool's schema, the tool lists per agent, `execute` |
| `agent/tools/run_tests.py` | The Coder's `run_tests` |
| `repro.py` | The reproduction check |
| `planner.py` | The plan schema and the scope check |
| `agent/checks/diff_checks.py` | The tamper detector, size and dependency checks |
| `agent/checks/lint_delta.py` | The lint and type delta |
| `attempts.py` | The attempt ledger |
| `config.py` | Every limit (`Limits`) and the live-mode settings |
| `prompts.py` | The system prompts and hand-over messages |
| `llm/` | The model clients (`openai_client.py`, `bedrock.py`) and the replay fakes (`replay.py`) |
| `sandbox/` | The `Sandbox` interface, the Docker backend, the canary |
| `runlog.py` | The run log |
| `github/` | The demo service: webhook, GitHub client, approval gate |
| `evaluation.py`, `oracle.py`, `report.py`, `stats.py` | Evaluation, hidden-test judging, tables with intervals |
