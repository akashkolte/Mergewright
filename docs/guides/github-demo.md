# GitHub demo: issue → approved pull request

A demo of the loop in spec Section 7.1 on your own test repo: you add the label `mergewright` to
an issue, Mergewright fixes the bug, posts the diff as one comment, waits for `/approve`, then
pushes branch `mergewright/<run-id>` and opens a pull request ("Fixes #N"). It never merges.

**Demo only.** Run state is kept in memory: if the server stops while a run waits for
`/approve`, that run is lost. There is no 72 h expiry. Phase 3 moves this onto Temporal.
Comments and the PR appear under your own GitHub account, because the demo uses your token.

## What you need

- Docker running, the venv set up, and the sandbox image:
  `docker build -t mergewright-python:1 docker/python`
- This branch: `git checkout github-demo && pip install -e ".[dev]"`
- The GitHub CLI `gh` (logged in), or the GitHub website for the same steps.
- Node.js for `npx smee-client`, which forwards GitHub's webhooks to your laptop.

## Steps

1. **Make the test repo** (a copy of `examples/buggy_calc`, so the recorded model replies fit):

   ```bash
   cp -R examples/buggy_calc ~/mw-demo-calc && cd ~/mw-demo-calc
   rm -rf .pytest_cache __pycache__ tests/__pycache__
   git init -b main && git add -A && git commit -m "buggy calc"
   gh repo create <your-login>/mw-demo-calc --private --source . --push
   gh label create mergewright -R <your-login>/mw-demo-calc
   cd -
   ```

2. **Make a token.** GitHub → Settings → Developer settings → Personal access tokens →
   Fine-grained tokens → Generate. Repository access: only `mw-demo-calc`. Repository
   permissions: Contents, Issues and Pull requests: Read and write (Metadata: Read is added
   automatically). Copy the token.

3. **Make a webhook secret:** `python -c "import secrets; print(secrets.token_hex(32))"`.

4. **Fill `.env`** (in the Mergewright folder; never commit it):

   ```
   GITHUB_TOKEN=<the token>
   GITHUB_WEBHOOK_SECRET=<the secret>
   MERGEWRIGHT_APPROVERS=<your-login>
   ```

   For `--llm live`, also set the model settings described in `.env.example`.

5. **Get a forwarding URL.** Open https://smee.io/new and copy the URL. In a second terminal:

   ```bash
   npx smee-client --url https://smee.io/<your-channel> --target http://127.0.0.1:8080/webhooks/github
   ```

6. **Add the webhook** on the repo: Settings → Webhooks → Add webhook. Payload URL: the smee
   URL. Content type: `application/json`. Secret: the secret from step 3. Events: "Let me select
   individual events" → **Issues** and **Issue comments**. Save.

7. **Start Mergewright** (third terminal, venv active, in the Mergewright folder):

   ```bash
   mergewright serve --llm replay     # recorded model replies: no model key needed
   # or: mergewright serve --llm live # your model from .env
   ```

   The default is `--system s2`, the full Phase 2 system: the Tester must first show the bug with
   a failing test, the Planner plans the fix, the Coder writes it, and the checks (diff checks,
   tamper detector, lint delta) must pass. So a PR opens only when a reproduction test fails on
   base and passes with the fix. `--system b_tp` is the same without the checks, `b_t` also
   without the Planner, and `base` is the Milestone 2 agent. Recorded replies exist for all of
   them. The PR is always a draft: a human marks it ready and merges it.

   To run the agent in Docker (the port is open on this laptop only):

   ```bash
   docker compose run --rm -p 127.0.0.1:8080:8080 agent \
     mergewright serve --llm replay --host 0.0.0.0
   ```

   It prints `listening on http://127.0.0.1:8080/webhooks/github` (in Docker: `0.0.0.0:8080`).

8. **Open an issue and add the label:**

   ```bash
   gh issue create -R <your-login>/mw-demo-calc \
     --title "median() is wrong for even lists" --body-file examples/inputs/buggy_calc_issue.md
   gh issue edit <number> -R <your-login>/mw-demo-calc --add-label mergewright
   ```

9. **Watch.** The server log shows the run. In about a minute the issue gets one comment:
   "RUNNING", then the diff with "Reply `/approve` … or `/reject <reason>`".

10. **Approve:** comment `/approve` on the issue. The comment changes to `PR_OPENED` with the
    PR link. Open the PR: branch `mergewright/<run-id>`, "Fixes #<number>". Merge it yourself
    if you like; Mergewright never merges.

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
