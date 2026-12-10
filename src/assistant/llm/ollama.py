"""Local Ollama LLM adapter (skeleton).

TODO(CLASS_DIAGRAM §12 step 1): implement ``generate`` with
``httpx.AsyncClient`` against a local Ollama server and translate its payload
to :class:`LLMResponse` at this boundary.
"""

from __future__ import annotations

from assistant.config.settings import Settings
from assistant.llm.protocol import (
    LLMCapabilities,
    LLMProvider,
    LLMRequest,
    LLMResponse,
)


class OllamaProvider(LLMProvider):
    """Local Ollama provider; behaviour is a later TDD slice."""

    def __init__(self, settings: Settings) -> None:
        self._settings = settings

    @property
    def capabilities(self) -> LLMCapabilities:
        return LLMCapabilities(tool_calling=True, structured_output=False)

    async def generate(self, request: LLMRequest) -> LLMResponse:
        raise NotImplementedError(
            "OllamaProvider.generate is pending (CLASS_DIAGRAM §12 step 1)."
        )

    async def aclose(self) -> None:
        return None
