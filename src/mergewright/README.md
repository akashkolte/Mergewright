# Map of `src/mergewright/`

| Folder or file | What it does |
|---|---|
| `agent/` | The agents and their loop. |
| `agent/graph.py` | The Base graph: Coder and Validator. |
| `agent/pipeline.py` | The `s2` pipeline: Tester, Planner, Coder, Validator. |
| `agent/prompts.py` | All prompt text. Its bytes are hashed into eval results. |
| `agent/tools.py` | The tools each agent may call, and their limits. |
| `agent/planner.py` | The Planner agent. |
| `agent/repro.py` | The check that a reproduction test fails on base code. |
| `agent/attempts.py` | The record of each Coder attempt. |
| `agent/repomap.py` | The short map of the repo shown to the agents. |
| `agent/checks.py` | Code checks on the patch (scope, tamper, lint). |
| `agent/runner.py` | Runs one agent on one repo, start to end. |
| `agent/runlog.py` | Writes the run record. |
| `llm/` | Model clients (OpenAI-style, Bedrock) and the replay fakes. `from mergewright.llm import ...` still works. |
| `evaluation/` | Scoring agents on tasks. |
| `evaluation/harness.py` | `mergewright eval`: runs trials and writes results. |
| `evaluation/report.py` | `mergewright report`: Markdown tables. |
| `evaluation/stats.py` | Bootstrap intervals and McNemar test. |
| `evaluation/selection.py` | The rule that picks dev tasks. |
| `github/` | The GitHub flow: webhook, client, service. |
| `sandbox/` | The Docker sandbox and the canary. |
| `environments.py`, `tasks.py`, `oracle.py`, `testing.py` | Task repos, the task format, the hidden-test oracle, test running. |
| `config.py` | Settings and run limits. |
| `__main__.py` | The `mergewright` command line. |

## Why some files stay at the top

The verdict code (`environments.py`, `oracle.py`, `tasks.py`, `testing.py` and `sandbox/`) is
fingerprinted by file path and bytes. If one of these files moves or changes, every task
validation becomes stale and evals refuse to run. So they stay where they are.
