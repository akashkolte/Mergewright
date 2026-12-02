"""Replay and recording: ScriptedLLM plays saved responses; RecordingLLM saves a live run."""

from __future__ import annotations

import json
from dataclasses import asdict
from pathlib import Path
from typing import Any

from mergewright.llm.types import LLMClient, LLMError, LLMResponse


class ScriptedLLM:
    """Returns the given responses in order, whatever the input. Fails when they run out."""

    def __init__(self, responses: list[LLMResponse], model: str = "scripted") -> None:
        self.model = model
        self._responses = list(responses)
        self.calls = 0

    def complete(self, messages: list[dict[str, Any]], tools: list[dict[str, Any]]) -> LLMResponse:
        if self.calls >= len(self._responses):
            raise LLMError("scripted responses exhausted")
        response = self._responses[self.calls]
        self.calls += 1
        return response

    @classmethod
    def from_file(cls, path: Path) -> ScriptedLLM:
        return cls(*_read_replay(path))


def _read_replay(path: Path) -> tuple[list[LLMResponse], str]:
    """Read a replay file written by RecordingLLM: the responses and the model name."""
    data = json.loads(path.read_text())
    return [LLMResponse.from_dict(r) for r in data["responses"]], data["model"]


class RecordingLLM:
    """Passes calls to a live client and saves every response to a replay file."""

    def __init__(self, inner: LLMClient, path: Path) -> None:
        self.model = inner.model
        self._inner = inner
        self._path = path
        self._responses: list[dict[str, Any]] = []

    def complete(self, messages: list[dict[str, Any]], tools: list[dict[str, Any]]) -> LLMResponse:
        response = self._inner.complete(messages, tools)
        self._responses.append(asdict(response))
        payload = {"model": f"replay of {self.model}", "responses": self._responses}
        self._path.write_text(json.dumps(payload, indent=2) + "\n")
        return response
