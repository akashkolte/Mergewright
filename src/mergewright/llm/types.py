"""The model interface: the LLMClient protocol, its response types and its errors."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Protocol


class LLMError(Exception):
    """The model could not be reached or returned something unusable."""


class LLMUnavailable(LLMError):
    """The endpoint failed the call after the client's retries: connection error, timeout, 408,
    429 or 5xx (spec 9.1 FAILED_INFRA, not the agent's failure). Other 4xx (a wrong key or model
    name) and unusable replies stay LLMError: they are configuration or model faults."""


@dataclass
class ToolCall:
    id: str
    name: str
    arguments: str  # raw JSON text from the model; validated by the tool registry


@dataclass
class LLMResponse:
    content: str | None = None
    tool_calls: list[ToolCall] = field(default_factory=list)
    prompt_tokens: int = 0
    completion_tokens: int = 0

    def as_message(self) -> dict[str, Any]:
        """The assistant message in OpenAI chat format, to append to the history."""
        message: dict[str, Any] = {"role": "assistant", "content": self.content or ""}
        if self.tool_calls:
            message["tool_calls"] = [
                {
                    "id": call.id,
                    "type": "function",
                    "function": {"name": call.name, "arguments": call.arguments},
                }
                for call in self.tool_calls
            ]
        return message

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> LLMResponse:
        calls = [ToolCall(**call) for call in data.get("tool_calls", [])]
        return cls(
            content=data.get("content"),
            tool_calls=calls,
            prompt_tokens=data.get("prompt_tokens", 0),
            completion_tokens=data.get("completion_tokens", 0),
        )


class LLMClient(Protocol):
    model: str

    def complete(self, messages: list[dict[str, Any]], tools: list[dict[str, Any]]) -> LLMResponse:
        """Return the model's next message: text, tool calls, or both."""
        ...


RETRY_STATUS = {408, 429, 500, 502, 503, 504}  # the openai SDK retries the same statuses
