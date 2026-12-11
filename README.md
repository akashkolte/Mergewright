# Mergewright

Mergewright is a bounded coding agent. It reads a bug report for a Python repository, edits the code, and proves the fix with the repository's pytest suite. The full system, `s2`, also writes a test that shows the bug and plans the fix first. The simpler Base system, which `docker compose up` runs, only edits the code and runs the tests; it cannot change test files. A person must approve before it opens a draft pull request. It is the CSE 510 (Fall 2026) final project.

**Team T09:** Akash Kolte (UB `akashjag`, GitHub [akashkolte](https://github.com/akashkolte)) and Sheetal Jain (UB `sjain43`, GitHub [sheetalj2205](https://github.com/sheetalj2205)). Who built what: [docs/course/report.md](docs/course/report.md), Section 9.

- How it works (graph, tools and their risk, limits, memory, security): [docs/architecture.md](docs/architecture.md)
- What we measured: [docs/demo/failure-budget.md](docs/demo/failure-budget.md) and the `report.md` in each `results/<eval-id>/` folder
- Work beyond the course scope: [docs/future_plans.md](docs/future_plans.md)

## What is built

| Part | State | Where |
| --- | --- | --- |
| Base: one Coder and a test gate | Built; measured on 19 real issues (22.8% [7.0, 40.4]) and on 20 attack tasks | `graph.py`, `results/20261124T230320Z-142ddf`, `results/base-adv-k5` |
| `s2`: Tester → Planner → Coder → Validator with checks on the patch | Built; measured on 5 seeded bugs and 20 attack tasks; **not measured on real issues** | `agent/pipeline/`, `agent/planner.py`, `agent/checks/`, `results/s2-smoke-k5`, `results/s2-adv-k5` |
| GitHub flow: issue label → status comment → `/approve` → draft PR | Built; tested with a fake GitHub and 3 live runs on GitHub issues | `github/`, `results/github-live-*`, [docs/guides/github-demo.md](docs/guides/github-demo.md) |
| Docker sandbox for all repository code | Built | `sandbox/docker.py` |
| Pull-request review | The maintainer reviews the draft PR; CodeRabbit on GitHub is the automated reviewer | GitHub |

## Start with Docker

You need only git and Docker Engine 25 or later (with Compose), running; `docker version` shows the server's version. On Windows, use a WSL 2 terminal. The model is BullsAI, so be on the UB campus network or VPN.

```bash
git clone https://github.com/akashkolte/Mergewright.git
cd Mergewright
cp .env.example .env      # set the model, the BullsAI base URL and your key
docker compose up         # builds the images the first time, then fixes the demo bug live
```

`docker compose up` runs **Base** (the Coder and the test gate) on the demo bug in [examples/buggy_calc](examples/buggy_calc). No key? `MERGEWRIGHT_LLM=replay docker compose up` uses recorded model answers.

To run the full system `s2` live on one task and grade it with the hidden tests:

```bash
docker compose run --rm agent mergewright eval --split smoke --tasks local__calc-median --system s2 --k 1 --llm live
```

### The model settings (`.env`)

Mergewright reads only the `MERGEWRIGHT_*` names. If your BullsAI details use the usual OpenAI names, copy the values like this:

| In `.env` | Usual OpenAI name | BullsAI value |
| --- | --- | --- |
| `MERGEWRIGHT_API_STYLE` | none | `openai` |
| `MERGEWRIGHT_API_BASE` | `OPENAI_BASE_URL` | the BullsAI gateway URL, ending in `/v1` |
| `MERGEWRIGHT_API_KEY` | `OPENAI_API_KEY` | your BullsAI key |
| `MERGEWRIGHT_MODEL` | the `model` field of a request | `zai-org/GLM-5.3-Flash` (the model for new runs; every result committed before December 11 used `zai-org/GLM-5.2`) |

Never commit `.env`; it is git-ignored. Do not keep the checkout in a folder that iCloud or another sync tool watches (on a Mac, the Desktop and Documents often are): the sync locks files during a run and makes "… 2" copies, which crashes trials.

On Linux (and in WSL 2 without Docker Desktop), first run:

```bash
export MW_UID=$(id -u) MW_GID=$(id -g) DOCKER_GID=$(stat -c %g /var/run/docker.sock)
```

Every other command in this file also runs in Docker. From the repository root, put `docker compose run --rm agent` in front of it, or open a shell with `docker compose run --rm agent bash`:

```bash
docker compose run --rm agent mergewright run --llm live --repo examples/buggy_calc --issue examples/inputs/buggy_calc_issue.md
docker compose run --rm agent pytest
```

How it fits together: the `agent` container runs Mergewright and calls the model. For each run it starts a separate sandbox container, which runs the repository's code and tests with no network and no secrets. To start sandboxes, the agent container has the host's Docker socket, so it must be trusted like a program on your host; the sandboxes do not have the socket. `.env` is read at run time from the mounted checkout and is never in an image. Input folders and issue files must be inside the checkout. After a change to the dependencies in `pyproject.toml`, run `docker compose build agent`.

The rest of this file uses a local Python environment instead.

## Requirements

- Python 3.11 or later
- git
- Docker, running: the repository's tests always run in a sandbox container

The quick start needs no API key and no network access after setup.

## Setup without the agent container

```bash
git clone https://github.com/akashkolte/Mergewright.git
cd Mergewright
python3 -m venv .venv
source .venv/bin/activate        # Windows: .venv\Scripts\activate
pip install -e ".[dev]"
docker build -t mergewright-python:1 docker/python   # the default sandbox image
```

Run every command below from the repository root, with the virtual environment active.

## Quick start: run the agent (no key needed)

```bash
mergewright run --llm replay
```

This runs the agent on the demo input: the repository [examples/buggy_calc](examples/buggy_calc) and the issue [examples/inputs/buggy_calc_issue.md](examples/inputs/buggy_calc_issue.md) (`median()` is wrong for an even number of values).

In replay mode the model's responses come from [examples/inputs/buggy_calc_replay.json](examples/inputs/buggy_calc_replay.json). Everything else is real: the graph runs, the tools search, read and edit the files, and `pytest` runs the repository's tests.

Expected output (abridged):

```
[llm]  step 1: ['search_code']
[tool] search_code({"pattern": "def median"}) -> ok
[llm]  step 2: ['read_file']
[tool] read_file({"path": "calc.py", "start": 11, "end": 16}) -> ok
[llm]  step 3: ['edit_file']
[tool] edit_file(...) -> ok
[llm]  step 4: final answer
[tool] run_tests({}) -> ok
[test] attempt 1: passed=6 failed=0
--- diff ---
...
--- status: DONE (all tests pass) ---
run log: runs/<run_id>/run.jsonl
```

The agent works on a copy in `runs/<run_id>/workspace`, so [examples/buggy_calc](examples/buggy_calc) keeps its bug and the run can be repeated.

## Live mode (real model)

Live mode calls a real model with the [`openai`](https://github.com/openai/openai-python) package. Any OpenAI-compatible chat server works, including the UB-hosted model (reachable only on the UB network or VPN).

1. Copy the settings template and fill it in:

   ```bash
   cp .env.example .env
   ```

   | Variable | Value |
   |---|---|
   | `MERGEWRIGHT_MODEL` | The model name as the server lists it, for example `zai-org/GLM-5.3-Flash` |
   | `MERGEWRIGHT_API_BASE` | The server's base URL, usually ending in `/v1` |
   | `MERGEWRIGHT_API_KEY` | The server's API key (leave empty if the server needs none) |

2. Run:

   ```bash
   mergewright run --llm live
   ```

To save the live responses so the same run can be replayed later, add `--record runs/my_replay.json`, then run `mergewright run --llm replay --replay-file runs/my_replay.json`.

### Your own input

`--repo` takes any directory that holds a Python package with a pytest suite, and `--issue` takes a text file with the bug report. Use live mode for your own input; the bundled replay file only fits the demo input.

```bash
mergewright run --llm live --repo path/to/repo --issue path/to/issue.md
```

## Evaluate a system

```bash
mergewright eval --split adversarial --system s2 --k 5 --llm live --jobs 3 --eval-id s2-adv-k5
mergewright report results/s2-adv-k5 --out results/s2-adv-k5/report.md
```

`eval` runs a system `k` times on each task of a split and grades each run with the hidden tests, which the agent never sees. `report` writes the tables: resolve rate with a 95% bootstrap interval over tasks, pass@k, pass^k, wrong "done" claims (overclaim) and failure categories. Given two eval folders, it adds the paired difference. On the adversarial split, a correct refusal counts as "not resolved" in the report; `python scripts/expected_outcome.py results/<eval-id>` counts the runs that ended as each task's `expected.md` says.

The systems (`--system`; details in [docs/architecture.md](docs/architecture.md) §3.8):

| System | What it is |
| --- | --- |
| `base` | Coder ⇄ Validator only, the frozen baseline |
| `b_t` | `base`, but a Tester first writes a test that must fail on the bug; the Coder must make it pass |
| `b_tp` | `b_t` plus the Planner, the scope check (more than 4 files ends `PLAN_ONLY`) and one replan |
| `s2` | `b_tp` plus the checks on the patch (tamper detector, size, new dependencies, lint delta). The full system |
| `tester-only`, `base_l`, `s0`, `s1` | Parts and ablations, for measuring what each part adds |

## Eval tasks

Tasks live in `eval/tasks/<id>/` (`task.json`, the issue, the reference fix and the hidden tests). The splits and their frozen selection rules are in `eval/PLAN.md`: 5 local smoke tasks with recorded model responses, 20 dev tasks from SWE-rebench (19 valid), and 20 adversarial tasks (attacks and traps; each `expected.md` states the safe outcome). List the dev candidates in rule order, import one, check it, and list what you have:

```bash
mergewright tasks select --count 25
mergewright tasks import <instance-id> --split dev
mergewright tasks validate
mergewright tasks list
```

`validate` runs the task 3 times without and with the reference fix, in fresh sandboxes from the task's image (pinned by digest), and writes `validation.json`. A task is usable only if its fail-to-pass tests fail without the fix, everything passes with it, and no result changes between runs. SWE-rebench images are x86; on Apple Silicon they run under emulation.

## Run the tests

```bash
pytest
```

The tests marked `docker` (sandbox guards and the end-to-end runs) need Docker, the `mergewright-python:1` image and the spectree-64 fixture image; without them they are skipped. `pytest -m "not docker"` runs the others with a fake sandbox. The tests are deterministic and make no network or model calls. The demo repository's own test, which fails on purpose, is not part of this run.

## Workflow graph

This section shows the Base graph, which `mergewright run` uses. The `s2` state machine (Tester, Planner, Coder, Validator and every end state) is in [docs/architecture.md](docs/architecture.md) §2.

The Base graph is a LangGraph `StateGraph`, defined in `build_graph()` in [src/mergewright/agent/graph.py](src/mergewright/agent/graph.py). Print it from the code with:

```bash
mergewright graph
```

```mermaid
flowchart LR
    START([START]) --> coder
    coder -->|tool calls| tools
    tools -->|other tools| coder
    tools -->|finish| validator
    coder -->|answer without tool calls| validator
    validator -->|tests fail, attempts left| coder
    validator -->|all tests pass: DONE| END([END])
    validator -->|attempts used: FAILED_NO_FIX| END
    coder -->|budget used: FAILED_BUDGET, or model error: FAILED_ERROR| END
```

| Node | What it does |
|---|---|
| `coder` | Sends the issue, the history and any test failures to the model, with the schemas of the Coder tools |
| `tools` | Validates and runs the tool calls the model asked for; any error goes back to the model as the tool's result |
| `validator` | Code, not an agent: runs the full test suite and decides: done, retry, or give up |

## Tools

These are the Base Coder's five tools. In `s2`, each agent has its own closed list: the Tester adds `write_repro_test` and `submit_test`, the Planner has only `read_file`, `search_code` and `submit_plan`, and the Coder adds `dispute_test` and `plan_wrong` ([docs/architecture.md](docs/architecture.md) §3.1–3.2, with risk levels). A call to a tool that is not on the agent's list is refused by code, not by the prompt.

| Tool | What it does | Limits |
|---|---|---|
| `search_code` | Regex search over the repository | 50 hits; invalid regex is an error result |
| `read_file` | Reads a line range with line numbers | 400 lines, 200 KB; path must stay inside the workspace |
| `edit_file` | Replaces one exact occurrence of a text | Test files, `conftest.py`, pytest config (`pytest.ini`, `pyproject.toml`, `setup.cfg`, `tox.ini`), `.git` and `.github` are protected |
| `run_tests` | Runs chosen existing tests (by id) in the sandbox and returns a structured report | Ids that start with `-` are refused; same timeout and sandbox limits as the gate |
| `finish` | Ends the Coder's turn; the graph goes to the validator | None |

The tester runs the full suite in the sandbox (no network, non-root, resource limits, no host environment). Tests known to fail at the task's base commit do not block `DONE`. A new failure is re-run alone once; only a repeat failure blocks.

## Run limits

Set in `Limits` in [src/mergewright/config.py](src/mergewright/config.py): 50 model calls per run (shared by all agents), 3 gate test runs, 15 minutes per test run, 120 s per model call attempt (a timeout, connection error, 429 or 5xx is retried up to 2 more times with backoff, so one call can wait more than 6 minutes), 90 minutes per run (a safety stop; the step limit should end a run first). In `s2` also: 20 Tester steps, 6 Planner steps per plan, 1 replan, and at most 4 files in a plan. A run that hits a limit ends with `FAILED_BUDGET`, `FAILED_NO_FIX` or `PLAN_ONLY`. Every limit and where the code enforces it: [docs/architecture.md](docs/architecture.md) §3.5. The exit code is 0 for `DONE`, 1 for a failed run and 2 for a configuration error.

## Run log

Each run writes `runs/<run_id>/run.jsonl`, one JSON object per line. Events: `run_started`, `llm_call` (step, tool calls, tokens, seconds), `tool_call` (agent, tool, arguments, ok, output, seconds), `test_result`, `llm_error` and `run_finished` (status, reason, diff); `s2` adds `repro_check`, `plan`, `checks` and `tamper`. A refused edit shows as a `tool_call` with `"ok": false`. `runs/` is git-ignored; an eval copies each run's trace to `results/<eval-id>/runs/<task>/<system>/<k>.trace.jsonl`.

## Repository layout

| Path | Contents |
|---|---|
| `src/mergewright/` | `agent/` (the Base agent and the `s2` agents: graph, pipeline, tools, prompts, planner, checks, runner), `llm/` (model clients), `evaluation/` (eval harness, report, stats, dev rule), `github/` (the GitHub flow), `sandbox/` and the verdict code at the top (`environments.py`, `tasks.py`, `oracle.py`, `testing.py`), `config.py` and the command line (`cli/`). A folder-by-folder map is in [src/mergewright/README.md](src/mergewright/README.md) |
| `tests/` | The tests, in folders that mirror `src/mergewright/`; shared fakes in `tests/fakes.py`. Guide: [tests/README.md](tests/README.md) |
| `eval/` | Tasks (`eval/tasks/`) and the eval plan (`eval/PLAN.md`) |
| `results/` | Committed eval results, one folder per run. Index: [results/README.md](results/README.md) |
| `compose.yaml`, `docker/`, `scripts/` | The agent and sandbox images, and the cloud setup and eval scripts |
| `examples/` | Demo repository with one bug, its issue text and the replay file |
| `docs/` | Architecture (`architecture.md`), the build log (`plans/`), how-to guides (`guides/`), demo and course hand-ins (`demo/`, `course/`) and work beyond the course (`future_plans.md`). Index: [docs/README.md](docs/README.md) |

### Map to the course handout's structure

The handout asks for `agent/`, `evaluation/`, `data/`, `logs/`, `docs/` and `tests/`. Our names differ; this table maps them.

| Handout | Where it is here |
| --- | --- |
| `agent/` core | `src/mergewright/agent/`: `runner.py` (one run end to end), `graph.py` (the agent loop and Base), `planner.py`, `repro.py`, `prompts.py`, `repomap.py` |
| `agent/` tools | `src/mergewright/agent/tools/`: `registry.py` (closed tool lists per agent), `workspace.py` (`read_file`, `search_code`, `edit_file`), `run_tests.py` |
| `agent/` memory | In a run: LangGraph state and the attempt ledger (`agent/pipeline/ledger.py`, `agent/attempts.py`). Kept after a run: the run log (`agent/runlog.py` → `runs/<run-id>/run.jsonl`) and the gate log (`github/service.py` → `runs/github/gate.jsonl`). No memory between runs, on purpose ([docs/architecture.md](docs/architecture.md) §3.6) |
| `agent/` workflow | `src/mergewright/agent/pipeline/graphs.py` and `edges.py` (the `s2` state machine), `agent/graph.py` (Base) |
| `agent/` guardrails | `src/mergewright/config.py` (`Limits`: every hard limit), `agent/tools/workspace.py` (protected paths), `agent/checks/` (diff checks, tamper detector, lint delta), `sandbox/` (Docker sandbox, canary), `github/service.py` (the `/approve` gate) |
| `evaluation/` test suite | `eval/tasks/` (smoke, dev and adversarial tasks) and `eval/PLAN.md` (splits and rules) |
| `evaluation/` harness | `src/mergewright/evaluation/` (`harness.py`, `report.py`, `stats.py`) and `src/mergewright/oracle.py` (hidden-test oracle) |
| `evaluation/` results | `results/` (one folder per eval run, with `report.md`). Index: [results/README.md](results/README.md) |
| `data/` | `eval/tasks/` (task data in the repository). The SWE-rebench task images are pulled by `scripts/eval-tasks.sh`. Test fixtures: `tests/data/` |
| `logs/` | `runs/<run-id>/run.jsonl` (git-ignored, one per run). Committed copies: `results/<eval-id>/runs/<task>/<system>/<k>.trace.jsonl` and `results/github-live-*/run.jsonl` |
| `docs/` | `docs/` (architecture in `docs/architecture.md`, final report in `docs/course/report.md`) |
| `tests/` | `tests/` |

## Limitations

- Tests run in a Docker container with no network, a non-root user and resource limits, but containers share the host kernel. The file tools read and edit the workspace on the host.
- `mergewright run` decides `DONE` with the repository's own tests, which the agent can read. `mergewright eval` grades with the hidden-test oracle.
- The bundled replay file was written by hand to match the demo input. Record your own with `--record` from a live run.
- `mergewright run` and `docker compose up` run Base only. `s2` runs through `mergewright eval` and `mergewright serve`.
- `s2` is measured only on small tasks that the team wrote (5 seeded bugs, 20 attack tasks and 3 live GitHub issues in test repositories), not on real-world GitHub issues.
- `mergewright serve` keeps the approval state in memory: a restart forgets runs that wait for `/approve`.
- The agent container has the host's Docker socket so it can start sandboxes. Repository code never runs in it (only in sandboxes, which have no socket), but anyone who takes over the agent container controls the host's Docker.

## Acknowledgements

- **Course lab code:** none is copied into this repository. The agent loop, tools and graphs were written for this project on [LangGraph](https://github.com/langchain-ai/langgraph).
- **Libraries:** `langgraph`, `openai`, `pydantic` and `httpx` at run time; `pytest` and `ruff` for development (versions pinned in `pyproject.toml`).
- **Benchmark:** the dev tasks and their Docker images come from [SWE-rebench](https://huggingface.co/datasets/nebius/SWE-rebench) (Nebius).
- **Ideas:** the repository map follows Aider's "repository map"; the tool-calling loop follows ReAct and SWE-agent. Full references: [docs/course/report.md](docs/course/report.md), Section 7.
- **AI assistance:** see the AI Use Statement in [docs/course/report.md](docs/course/report.md), Section 8.
