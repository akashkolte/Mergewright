# GitHub flow: options, extras and troubleshooting

The step-by-step setup (fork a test repository, token, webhook, `.env`, start the server, label,
`/approve`) is in the README: [Run Mergewright on a GitHub issue](../../README.md#run-mergewright-on-a-github-issue).
This page adds the options, a run without a model key, and what to do when something fails.

A run that waits for `/approve` is saved in `runs/github/<run-id>/pending.json` and restored when
the server starts again; a run still in progress is lost if the server stops, and a waiting run
has no expiry. Comments and the PR appear under the account that owns the
token.

## Options of `mergewright serve`

- `--system`: `s2` (the default, the full system: the Tester must first show the bug with a
  failing test, the Planner plans the fix, the Coder writes it, and the checks must pass),
  `b_tp` (without the checks), `b_t` (also without the Planner) or `base` (the Coder alone).
  The PR is always a draft: a person marks it ready and merges it.
- `--llm live` uses the model in `.env`; `--llm replay` uses recorded model replies (below).
- `--image` sets the sandbox image the repository's tests run in (default `mergewright-python:1`).
- `--port`, `--host` and `--runs-dir` set where the server listens and where it writes logs.

## Without a model key: recorded replies

The recorded replies fit one repository only, an exact copy of `examples/buggy_calc`. Make that
repository, then follow the README steps 2 to 6 with `--llm replay` instead of `--llm live`:

```bash
cp -R examples/buggy_calc ~/mw-demo-calc && cd ~/mw-demo-calc
rm -rf .pytest_cache __pycache__ tests/__pycache__
git init -b main && git add -A && git commit -m "buggy calc"
gh repo create <your-login>/mw-demo-calc --public --source . --push
gh label create mergewright -R <your-login>/mw-demo-calc
gh issue create -R <your-login>/mw-demo-calc --title "median() is wrong for even lists" --body-file <path to Mergewright>/examples/inputs/buggy_calc_issue.md
cd -
```

```bash
docker compose run --rm -p 127.0.0.1:8080:8080 agent mergewright serve --llm replay --host 0.0.0.0
```

## Things to try

- `/reject not like this` → the comment shows `REJECTED`; no branch, no PR.
- `/approve` from an account not in `MERGEWRIGHT_APPROVERS` → ignored (only the server log says so).
- Every `/approve` and `/reject` adds one line to the gate log, `runs/github/gate.jsonl`: time, user,
  decision, outcome (`approved`, `rejected`, `refused` or `ignored`) and why. Show it with
  `tail -n 3 runs/github/gate.jsonl`. The server log prints the same line, starting with `gate:`.
- Remove and add the label again after a run ends → a new run with a new run id.
- smee's web page lets you redeliver an event: a repeated delivery id is ignored.

## If something goes wrong

| Symptom | Likely cause |
|---|---|
| Server log shows `401` | The webhook secret differs from `.env`. smee can also change the body of issues with emoji or other non-ASCII text; keep the issue text plain, or use ngrok instead of smee |
| Nothing reaches the server | smee-client not running, wrong `--target`, or the webhook does not send Issues / Issue comments |
| Comment says `FAILED` with `git clone failed` | The token has no Contents access to this repo |
| `/approve` does nothing | Your login is not in `MERGEWRIGHT_APPROVERS`, or the run is not waiting (see the server log) |
| `the sandbox could not start` | Docker is not running, or the `mergewright-python:1` image is missing |
| With `--llm replay` the run fails | The repo is not an exact copy of `examples/buggy_calc`; use `--llm live` for other repos |
