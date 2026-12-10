"""Remote LLM adapter (skeleton).

TODO(CLASS_DIAGRAM §12 step 1): implement one remote provider. Secrets are
referenced by environment-variable name in ``provider_config``, never stored
in committed files (EC-09).
"""

from __future__ import annotations

from assistant.config.settings import Settings
from assistant.llm.protocol import (
    LLMCapabilities,
    LLMProvider,
    LLMRequest,
    LLMResponse,
)


class RemoteLLMProvider(LLMProvider):
    """OpenAI-compatible remote provider; behaviour is a later TDD slice."""

    def __init__(self, settings: Settings) -> None:
        self._settings = settings

    @property
    def capabilities(self) -> LLMCapabilities:
        return LLMCapabilities(tool_calling=True, structured_output=True)

    async def generate(self, request: LLMRequest) -> LLMResponse:
        raise NotImplementedError(
            "RemoteLLMProvider.generate is pending (CLASS_DIAGRAM §12 step 1)."
        )

    async def aclose(self) -> None:
        return None
