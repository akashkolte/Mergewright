"""OpenAIClient: a live model on any OpenAI-compatible chat server."""

from __future__ import annotations

from typing import Any

import openai

from mergewright.config import LiveSettings
from mergewright.llm.types import RETRY_STATUS, LLMError, LLMResponse, LLMUnavailable, ToolCall


class OpenAIClient:
    """A live model on an OpenAI-compatible server (POST {base_url}/chat/completions).

    The openai SDK retries connection errors, timeouts, 429 and 5xx with backoff. It does not
    retry other 4xx errors, such as a wrong model name or key, because they cannot succeed.
    """

    def __init__(
        self, settings: LiveSettings, timeout_s: float, retries: int = 2, client: Any = None
    ) -> None:
        self.model = settings.model
        self.served_models: set[str] = set()  # the model IDs the server reported
        self._client = client or openai.OpenAI(
            base_url=settings.api_base,
            api_key=settings.api_key or "unused",  # some local servers need no key
            timeout=timeout_s,
            max_retries=retries,
        )

    def complete(self, messages: list[dict[str, Any]], tools: list[dict[str, Any]]) -> LLMResponse:
        try:
            raw = self._client.chat.completions.create(
                model=self.model, messages=messages, tools=tools, temperature=0
            )
        except (openai.APIConnectionError, openai.APIStatusError) as exc:  # timeouts included
            status = getattr(exc, "status_code", None)
            unavailable = status is None or status in RETRY_STATUS
            raise (LLMUnavailable if unavailable else LLMError)(
                f"model call failed: {exc}"
            ) from exc
        except openai.OpenAIError as exc:
            raise LLMError(f"model call failed: {exc}") from exc
        if not raw.choices:
            raise LLMError("model returned no choices")
        if getattr(raw, "model", None):
            self.served_models.add(raw.model)
        return _parse_completion(raw)


def _parse_completion(raw: Any) -> LLMResponse:
    message = raw.choices[0].message
    calls = [
        ToolCall(id=call.id, name=call.function.name, arguments=call.function.arguments or "{}")
        for call in (message.tool_calls or [])
    ]
    usage = getattr(raw, "usage", None)
    return LLMResponse(
        content=message.content,
        tool_calls=calls,
        prompt_tokens=getattr(usage, "prompt_tokens", 0) or 0,
        completion_tokens=getattr(usage, "completion_tokens", 0) or 0,
    )
