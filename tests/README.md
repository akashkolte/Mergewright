# Tests

The folder mirrors `src/mergewright/`. To find the tests for a module, use the same path.
For example, `src/mergewright/agent/tools/workspace.py` is tested in
`tests/agent/tools/test_workspace.py`.

| Test folder | Tests for |
|---|---|
| `tests/agent/` | `agent/` (graph, planner, repro, checks, runner, ...) |
| `tests/agent/pipeline/` | `agent/pipeline/` (Tester, Planner, replan, edges, whole graphs) |
| `tests/agent/tools/` | `agent/tools/` (file tools, `run_tests`, registry) |
| `tests/llm/` | `llm/` (OpenAI client, Bedrock Converse) |
| `tests/evaluation/` | `evaluation/` (harness, report, stats, selection) |
| `tests/cli/`, `tests/github/`, `tests/sandbox/` | `cli/`, `github/`, `sandbox/` |
| `tests/test_*.py` | top-level modules (`config`, `environments`, `oracle`, `tasks`) |

Files that end in `_docker.py` need a Docker daemon and the `mergewright-python:1` image.
They carry the `docker` marker.

## Shared helpers

- `tests/fakes.py`: shared fakes (`LocalSandbox`, `ScriptedSandbox`, task builders).
- `tests/conftest.py`: shared fixtures.
- A package may have its own `helpers.py` and `conftest.py` for code that only its tests use
  (see `tests/agent/pipeline/`).

## Run

```bash
pytest                    # all tests
pytest -m "not docker"    # unit tests only; no Docker needed
pytest -m docker          # Docker tests only
pytest tests/agent/pipeline   # one folder
```

## Rules

Tests are deterministic: no network, no live model, no wall clock. Use `ScriptedLLM`, a fake
SDK client or a fake sandbox instead.
