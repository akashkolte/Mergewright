"""`mergewright run`: the agent on one repository and issue."""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

from mergewright.agent.runner import run_agent
from mergewright.cli.common import EXIT_CONFIG, EXIT_DONE, EXIT_FAILED
from mergewright.config import ConfigError, Limits, load_dotenv, load_live_settings
from mergewright.environments import LocalRepo
from mergewright.llm import LLMClient, RecordingLLM, ScriptedLLM, live_client
from mergewright.sandbox import SandboxError


def make_llm(args: argparse.Namespace, limits: Limits) -> LLMClient:
    if args.llm == "replay":
        if not args.replay_file.is_file():
            raise ConfigError(f"replay file not found: {args.replay_file}")
        return ScriptedLLM.from_file(args.replay_file)
    load_dotenv(Path(".env"), os.environ)
    client: LLMClient = live_client(load_live_settings(), timeout_s=limits.llm_timeout_s)
    return RecordingLLM(client, args.record) if args.record else client


def run_command(args: argparse.Namespace) -> int:
    limits = Limits()
    for path, what in ((args.repo, "repository"), (args.issue, "issue file")):
        if not path.exists():
            print(f"error: {what} not found: {path}", file=sys.stderr)
            return EXIT_CONFIG
    try:
        llm = make_llm(args, limits)
    except ConfigError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return EXIT_CONFIG

    env = LocalRepo(args.repo, image=args.image)
    try:
        result = run_agent(env, args.issue.read_text(), llm, args.runs_dir, limits)
    except SandboxError as exc:  # no Docker, daemon not running, image missing, ...
        print(f"error: the sandbox could not start: {exc}", file=sys.stderr)
        print("Docker is required; see the README for setup.", file=sys.stderr)
        return EXIT_CONFIG
    print("\n--- diff ---")
    print(result.diff or "(no changes)")
    print(f"--- status: {result.status} ({result.reason}) ---")
    print(f"run log: {result.run_dir / 'run.jsonl'}")
    return EXIT_DONE if result.status == "DONE" else EXIT_FAILED
