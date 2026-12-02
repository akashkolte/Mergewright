"""live_client: picks the live client for the configured API style."""

from __future__ import annotations

from mergewright.config import LiveSettings
from mergewright.llm.bedrock import BedrockConverseClient
from mergewright.llm.openai_client import OpenAIClient
from mergewright.llm.types import LLMClient


def live_client(settings: LiveSettings, timeout_s: float) -> LLMClient:
    """The live client for settings.api_style. The agent sees only the LLMClient interface."""
    if settings.api_style == "bedrock-converse":
        return BedrockConverseClient(settings, timeout_s=timeout_s)
    return OpenAIClient(settings, timeout_s=timeout_s)
