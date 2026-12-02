"""Exit codes and the replay-file name shared by the commands."""

from __future__ import annotations

from mergewright.tasks import REPLAY_FILE

EXIT_DONE, EXIT_FAILED, EXIT_CONFIG = 0, 1, 2


def replay_file(system: str) -> str:
    """A task's recorded model responses for a system: replay.json for base (it predates the
    other systems), replay.<system>.json for any other. Each system's agents ask different
    questions, so each needs its own script."""
    return REPLAY_FILE if system == "base" else f"replay.{system}.json"
