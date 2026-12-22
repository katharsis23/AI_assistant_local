"""Effective generation parameters and context budget (B2).

``settings.llm.options`` and ``settings.context`` are user configuration; the
values a request actually carries are derived from them here so budget and max
output stay aligned:

* the answer cap (``GenerationOptions.max_tokens``) defaults to
  ``context.reserved_output_tokens`` and is never larger than it, so a reply
  cannot outgrow the room reserved for it;
* the context budget never exceeds a provider's declared
  ``capabilities.context_window`` (``llm.provider_config.context_window``), and
  a window that leaves no room for context fails with ``ConfigError`` instead of
  overflowing every request.

Nothing here talks to a provider or mutates ``Settings``; both functions are
pure so callers and diagnostics see the same effective values.
"""

from __future__ import annotations

from pydantic import BaseModel

from assistant.errors import ConfigError
from assistant.models import GenerationOptions


class EffectiveBudget(BaseModel):
    """The context window actually used for one request."""

    context_budget_tokens: int
    reserved_output_tokens: int
    room_tokens: int


def effective_budget(
    *,
    context_budget_tokens: int,
    reserved_output_tokens: int,
    context_window: int | None = None,
) -> EffectiveBudget:
    """Compute the usable window, capped by a provider's declared window.

    ``context_window`` is capability metadata: ``None`` means the provider does
    not declare one, so the configured budget stands. When it is declared, the
    smaller of the two wins; a window that does not leave positive room for
    context after the reserve is a configuration error (EC-02).
    """
    budget = context_budget_tokens
    if context_window is not None:
        budget = min(budget, context_window)
    room = budget - reserved_output_tokens
    if room <= 0:
        raise ConfigError(
            "The context window leaves no room for context after the output "
            f"reserve: window={budget} reserved_output_tokens="
            f"{reserved_output_tokens}. Raise the window or lower the reserve.",
            code="invalid_config",
        )
    return EffectiveBudget(
        context_budget_tokens=budget,
        reserved_output_tokens=reserved_output_tokens,
        room_tokens=room,
    )


def effective_options(
    configured: GenerationOptions, *, reserved_output_tokens: int
) -> GenerationOptions:
    """Return the request options: a private copy capped by the reserve.

    ``max_tokens=None`` means "let the reserve decide", so the effective request
    always carries a concrete answer cap. ``Settings`` is never mutated and a
    provider may mutate the returned copy freely.
    """
    options = configured.model_copy(deep=True)
    options.max_tokens = min(
        options.max_tokens or reserved_output_tokens, reserved_output_tokens
    )
    return options
