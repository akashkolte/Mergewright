"""`mergewright serve`: the GitHub issue-to-PR demo server."""

from __future__ import annotations

import argparse
import os
import sys
from functools import partial
from pathlib import Path

from mergewright.agent.runner import run_agent
from mergewright.cli.common import EXIT_CONFIG, EXIT_DONE, replay_file
from mergewright.config import (
    ConfigError,
    Limits,
    load_dotenv,
    load_github_settings,
    load_live_settings,
)
from mergewright.evaluation.harness import SYSTEMS
from mergewright.github.client import GitHub
from mergewright.github.service import DemoService, make_server, run_git
from mergewright.llm import LLMClient, ScriptedLLM, live_client

# The smoke task with recorded responses for every system; `serve --llm replay` plays them.
MEDIAN_TASK = Path("eval/tasks/local__calc-median")


def serve_command(args: argparse.Namespace) -> int:
    limits = Limits()
    load_dotenv(Path(".env"), os.environ)
    try:
        github = load_github_settings()
        if args.llm == "replay":
            script = args.replay_file or MEDIAN_TASK / replay_file(args.system)
            if not script.is_file():
                raise ConfigError(f"replay file not found: {script}")
            script = script.resolve()

            def make_llm() -> LLMClient:  # a fresh script per run
                return ScriptedLLM.from_file(script)
        else:
            settings = load_live_settings()

            def make_llm() -> LLMClient:  # one client per run: parallel runs share no state
                return live_client(settings, timeout_s=limits.llm_timeout_s)
    except ConfigError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return EXIT_CONFIG
    system = SYSTEMS[args.system]
    service = DemoService(
        GitHub(github.token), run_git, args.runs_dir.resolve(), github.approvers, github.token,
        make_llm, run_agent_fn=partial(run_agent, build=system.build, start=system.start),
        image=args.image, log=lambda line: print(line, flush=True),
    )  # fmt: skip
    restored = service.restore()  # runs that waited for /approve when the server stopped
    if restored:
        print(f"restored {restored} run(s) that await approval", flush=True)
    server = make_server(service, github.webhook_secret.encode(), args.host, args.port)
    print(f"listening on http://{args.host}:{server.server_port}/webhooks/github (Ctrl-C stops)")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    return EXIT_DONE
