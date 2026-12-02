# Map of `src/mergewright/`

| Folder or file | What it does |
|---|---|
| `agent/` | The agents and their loop. |
| `agent/graph.py` | The Base graph: Coder and Validator. |
| `agent/pipeline/` | The `s2` pipeline: Tester, Planner, Coder, Validator. `from mergewright.agent.pipeline import ...` still works. |
| `agent/pipeline/tester.py` | The Tester state and nodes, the reproduction check, the Coder of `b_t`. |
| `agent/pipeline/ledger.py` | `base_l`: the attempt ledger, the loop guards, the ledger Validator. |
| `agent/pipeline/planning.py` | The Planner nodes, the checks step, the replan, the `s0` and `s1` ablations. |
| `agent/pipeline/edges.py` | The routing functions (`next_after_*`). Code reads the state; never an LLM. |
| `agent/pipeline/graphs.py` | The graph builders of every system. |
| `agent/prompts.py` | All prompt text. Its bytes are hashed into eval results. |
| `agent/tools/` | The tools each agent may call, and their limits. |
| `agent/tools/workspace.py` | `Workspace` and the file tools: read, search, edit, write the repro test. |
| `agent/tools/run_tests.py` | `run_tests`: the Coder's test run in the sandbox. |
| `agent/tools/registry.py` | The argument models, the `ToolSpec` table, the tool lists per agent, `execute`. |
| `agent/tools/base.py` | `ToolArgs`, `ToolResult` and the bad-argument error. |
| `agent/planner.py` | The Planner agent. |
| `agent/repro.py` | The check that a reproduction test fails on base code. |
| `agent/attempts.py` | The record of each Coder attempt. |
| `agent/repomap.py` | The short map of the repo shown to the agents. |
| `agent/checks/` | Code checks on the patch (scope, tamper, lint). |
| `agent/checks/diff_checks.py` | `check_diff` and `check_workspace`: size, plan, dependency, tamper, debug rules. |
| `agent/checks/diff_parse.py` | Reads a git diff into files, hunks and lines. |
| `agent/checks/findings.py` | `Finding`, the problem a check reports. |
| `agent/checks/lint_delta.py` | `lint_delta`: new lint and type problems on changed lines. |
| `agent/runner.py` | Runs one agent on one repo, start to end. |
| `agent/runlog.py` | Writes the run record. |
| `llm/` | Model clients (OpenAI-style, Bedrock) and the replay fakes. `from mergewright.llm import` gives the types, `live_client` and the replay fakes; import a concrete client from its own module. |
| `llm/types.py` | The `LLMClient` protocol, `LLMResponse`, `ToolCall` and the errors. |
| `llm/openai_client.py` | `OpenAIClient`: any OpenAI-compatible server. |
| `llm/bedrock.py` | `BedrockConverseClient` and the OpenAI-to-Converse translation. |
| `llm/replay.py` | `ScriptedLLM` (replay) and `RecordingLLM` (save a live run). |
| `llm/factory.py` | `live_client`: picks the client from `MERGEWRIGHT_API_STYLE`. |
| `evaluation/` | Scoring agents on tasks. |
| `evaluation/harness.py` | `mergewright eval`: runs trials and writes results. |
| `evaluation/report.py` | `mergewright report`: Markdown tables. |
| `evaluation/stats.py` | Bootstrap intervals and McNemar test. |
| `evaluation/selection.py` | The rule that picks dev tasks. |
| `github/` | The GitHub flow: webhook, client, service. |
| `sandbox/` | The Docker sandbox and the canary. |
| `environments.py`, `tasks.py`, `oracle.py`, `testing.py` | Task repos, the task format, the hidden-test oracle, test running. |
| `config.py` | Settings and run limits. |
| `__main__.py` | Entry point of `mergewright` and `python -m mergewright`. |
| `cli/` | The `mergewright` command line: `main` and the parser. |
| `cli/parser.py` | The argparse parser of every command. |
| `cli/run.py`, `cli/eval.py`, `cli/report.py`, `cli/tasks.py`, `cli/serve.py`, `cli/graph.py` | One module per command. |
| `cli/common.py` | Exit codes and the replay-file name. |

## Why some files stay at the top

The verdict code (`environments.py`, `oracle.py`, `tasks.py`, `testing.py` and `sandbox/`) is
fingerprinted by file path and bytes. If one of these files moves or changes, every task
validation becomes stale and evals refuse to run. So they stay where they are.
