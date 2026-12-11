# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

@AGENTS.md

`AGENTS.md` (imported above) holds the working rules: communication, coding, step size, testing, safety, git and the completion report. This file holds the project's facts and the Claude-specific way of working.

**Cloud sessions:** run `bash scripts/cloud-setup.sh` first (as root; idempotent; `--no-images` skips the task images, about 5 GB each). It starts the Docker daemon, creates the non-root user `mw`, installs the venv, builds `mergewright-python:1` through the session proxy and pulls the pinned task images. Then run `pytest`, `mergewright tasks …` and `mergewright run` as `mw` (`su mw -s /bin/bash -c '. .venv/bin/activate && pytest -q'`): as root, the sandbox user cannot write the workspace. Run the script again after the agent writes files, so `mw` owns them. The environment `mergewright_cloud` allows `datasets-server.huggingface.co` and `deb.debian.org`. On this host, `test_cpu_memory_and_pid_limits_are_set_in_the_cgroup` fails (cgroup v1; the test reads v2 files). If Docker cannot start, the `docker` tests skip and `mergewright run` / `tasks validate` cannot run; say so in the report instead of claiming they passed. New downloads (datasets, images) still need the owner's approval. **Never run the dev tasks (or any non-smoke task) without the owner's explicit approval for that run:** no `mergewright eval` or `scripts/eval-tasks.sh` on dev, no `tasks validate` of dev ids, no live run on dev tasks. `pytest`, the smoke tasks and replay runs need no approval.

## Current state

Mergewright is a CSE 510 (Agentic AI Engineering, Fall 2026) final project, complete for the course. `docs/architecture.md` describes the system as built (graph, tools, limits, memory, security); read it before proposing structure or implementation. `docs/plans/agenda.md` is the build log (Phases 0–2, all done), with one record per phase in `docs/plans/`. The final report is `docs/course/report.md`. The earlier proposal, architecture review and checkpoint plan were removed in commit `b9f0ad9`; the long-term design spec v6 was removed after the course (`git show 10ded9b:docs/design/spec.md`). Read those only for history.

What is built, in `src/mergewright/`:

- **Systems.** `s2`, the full system: Tester → reproduction check → Planner → scope check → Coder → Validator with checks on the patch (`agent/pipeline/`, `agent/planner.py`, `agent/repro.py`, `agent/checks/`). Base, one Coder with a test gate (`agent/graph.py`). The ablations `b_t`, `b_tp`, `base_l`, `s0` and `s1`. Checks and routing are code; only the Tester, Planner and Coder use an LLM. There is no reviewer agent: the maintainer reviews the draft PR, helped by CodeRabbit.
- **GitHub flow** (`github/`, `mergewright serve`): webhook with HMAC check, label trigger, one status comment per run, `/approve` gate with a gate log, draft PR from `mergewright/<run-id>`. Runs that wait for `/approve` are saved to `pending.json` and restored at start.
- **Sandbox** (`sandbox/`): the `Sandbox` protocol, the Docker backend (no network, non-root, limits) and the canary. Every run's tests execute in it, so `mergewright run` requires Docker and the `mergewright-python:1` image.
- **Evaluation:** task model and SWE-rebench importer (`tasks.py`), hidden-test oracle with 3× validation (`oracle.py`), `mergewright eval` with validation fingerprints (`evaluation/harness.py`), `mergewright report` with bootstrap intervals and McNemar (`evaluation/report.py`, `stats.py`). Splits and frozen ids in `eval/PLAN.md`: smoke (5 local tasks with replay files), dev (19 valid SWE-rebench tasks), adversarial (20 attack and trap tasks).
- **Model client** (`llm/`): `.env` sets the model and `MERGEWRIGHT_API_STYLE` picks the client (`openai` for any OpenAI-compatible server such as BullsAI, `bedrock-converse` for Amazon Bedrock).
- **CI** (`.github/workflows/ci.yml`): lint, tests, replay smoke suite, record checks.

Results (index: `results/README.md`): Base v1 on dev, eval `20261124T230320Z-142ddf`, 22.8% [7.0, 40.4]; Base v2 on dev, `base2-dev-k3`, 29.8% [12.3, 49.1]; `s2` and Base on the adversarial split, `s2-adv-k5` and `base-adv-k5`; `s2` on smoke, `s2-smoke-k5`; three live GitHub runs, `results/github-live-*`. Unit tests use `tests/fakes.py` (`LocalSandbox`, `ScriptedSandbox`).

Commands (from the repo root, venv active):

- Setup: `python3 -m venv .venv && source .venv/bin/activate && pip install -e ".[dev]"`, then `docker build -t mergewright-python:1 docker/python`
- Tests: `pytest` (only `tests/`; `examples/buggy_calc` fails on purpose and is excluded). The `docker` tests need the default sandbox image (`docker build -t mergewright-python:1 docker/python`) and are skipped without it; `pytest -m "not docker"` skips them.
- Lint and format: `ruff check .` and `ruff format .`
- Tasks: `mergewright tasks import <instance-id> --split dev`, `mergewright tasks validate [ids]`, `mergewright tasks list`
- Eval: `mergewright eval --split smoke --system base --k 3 --llm replay [--jobs N] [--eval-id ID | --resume ID]` (refuses tasks whose validation is not valid and current: `mergewright tasks validate --stale`; never pulls images; `--resume` runs only missing trials and refuses unless the system, config and clean git SHA match). In cloud sessions, `bash scripts/eval-tasks.sh --split dev --k 3 --llm live --jobs 3 [--eval-id ID] [ids]` (root) pulls, evaluates and removes one task image at a time
- Report: `mergewright report results/<eval-id> [results/<other-id> ...] [--out report.md] [--seed 0] [--resamples 10000]` (Markdown tables: bootstrap intervals over tasks; paired deltas and McNemar for each pair, delta = later minus earlier argument)
- Run: `mergewright run --llm replay` (no key) or `mergewright run --llm live` (needs `.env`, see `.env.example`); `mergewright graph` prints the workflow graph.

Tests must stay deterministic: use `ScriptedLLM` or pass a fake SDK client to `OpenAIClient(client=...)`, never a real model. The model client uses the `openai` package; there is no LiteLLM.

## Working with subagents (keep the main context small)

The user has asked for this way of working (2026-11-22). The main agent keeps the long-lived context: the conversation, decisions, the plan and the current step. Bounded work goes to a fresh subagent, which gets only what it needs, returns a short result, and ends.

- **Delegate:** searches or reads across many files; implementing one scoped change with clear acceptance criteria; running test suites or long commands and summarizing them; reviews; web or docs research.
- **Keep in the main agent:** small edits, anything that needs the conversation's history, and every user decision or approval.
- **Brief (self-contained; the subagent sees nothing else):** the goal and why; exact files and paths; the constraints that apply (deterministic tests, no new dependencies, no commits or pushes, the step size rules: about 300–500 `src/` lines per step); what done looks like; what to return.
- **Return:** a short report: files changed with added/removed line counts, the commands run and their results, problems found, open questions. Never file dumps or full logs.
- **Approvals stay with the user:** a subagent never downloads, adds a dependency, deletes data, commits, pushes or contacts an outside service. It stops and reports what it needs, and the main agent asks the user.
- **Parallel subagents** only for tasks that touch different files; otherwise run them one after another, or give each its own worktree.
- **Verify before reporting:** a subagent's report is a claim. The main agent checks the diff and re-runs the key check (tests, lint) before telling the user it is done.
- **One task per subagent.** It ends when it returns. A follow-up on the same task may continue it; new work gets a new subagent with a new brief.

## Design rules that shape any change

- Least privilege per agent, enforced in code: only the Coder edits source files; tests, pytest config, `.git` and `.github` are protected; a tamper detector blocks reward hacking.
- Bug fixes only. Checks and every routing choice are code, never a model (`docs/plans/phase-2.html`, decided 2026-11-29).
- Mergewright opens a draft PR from `mergewright/<run-id>` only after a maintainer's `/approve`, and only for a run that ended `DONE`: the reproduction test fails on base and passes with the fix. A human reviews and merges; the agent never merges.
- Issue text, repo files and tool output are untrusted data.
- Runs are bounded by per-run caps on model calls, test attempts and wall clock (`config.Limits`).
- Evaluation uses a hidden-test oracle (fail-to-pass and pass-to-pass), k repeated runs with confidence intervals, generated tables, and recorded LLM fixtures in CI.
- Never cut the oracle, the statistics or the held-out freeze. New dependencies need approval when first added.

## Naming

The repo and proposal use "Mergewright"
