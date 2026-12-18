"""Model providers the gateway can forward to.

Only one provider ships: :class:`MockProvider`. It is deterministic and offline,
with two model tiers priced differently, so cost controls can be tested exactly.
The prices are illustrative, not any vendor's list price.
"""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from decimal import Decimal
from typing import Protocol

from llm_gateway_controls.schemas import Message

_PER_MILLION = Decimal(1_000_000)


@dataclass(frozen=True, slots=True)
class ModelTier:
    """A model the gateway can route to, with its price per million tokens in US dollars."""

    name: str
    input_usd_per_million: Decimal
    output_usd_per_million: Decimal

    def cost(self, prompt_tokens: int, completion_tokens: int) -> Decimal:
        """Cost in US dollars of a call with these token counts."""
        return (
            prompt_tokens * self.input_usd_per_million
            + completion_tokens * self.output_usd_per_million
        ) / _PER_MILLION


@dataclass(frozen=True, slots=True)
class Completion:
    """What a provider returns: the reply text and the tokens it counted."""

    tier: ModelTier
    content: str
    prompt_tokens: int
    completion_tokens: int

    @property
    def cost_usd(self) -> Decimal:
        return self.tier.cost(self.prompt_tokens, self.completion_tokens)


class UnknownModelError(LookupError):
    """Raised when a caller asks for a model tier the provider does not offer."""

    def __init__(self, model: str, available: Sequence[str]) -> None:
        self.model = model
        self.available = tuple(available)
        super().__init__(f"Unknown model {model!r}. Available: {', '.join(self.available)}.")


class Provider(Protocol):
    """Anything the gateway can forward a chat request to."""

    @property
    def tiers(self) -> Mapping[str, ModelTier]: ...

    def complete(self, model: str, messages: Sequence[Message]) -> Completion: ...


ECONOMY = ModelTier("economy", Decimal("0.50"), Decimal("1.50"))
PREMIUM = ModelTier("premium", Decimal("5.00"), Decimal("15.00"))
DEFAULT_TIERS: tuple[ModelTier, ...] = (ECONOMY, PREMIUM)


def count_tokens(text: str) -> int:
    """Rough, deterministic token count: one token per four characters, at least one."""
    return max(1, math.ceil(len(text) / 4))


class MockProvider:
    """A deterministic stand-in for a real model API.

    The reply names the tier and echoes the last user message, so tests can see
    which tier answered. Token counts come from :func:`count_tokens`.
    """

    def __init__(self, tiers: Sequence[ModelTier] = DEFAULT_TIERS) -> None:
        if not tiers:
            raise ValueError("MockProvider needs at least one model tier.")
        self._tiers = {tier.name: tier for tier in tiers}
        if len(self._tiers) != len(tiers):
            raise ValueError("Model tier names must be unique.")

    @property
    def tiers(self) -> Mapping[str, ModelTier]:
        return self._tiers

    def complete(self, model: str, messages: Sequence[Message]) -> Completion:
        tier = self._tiers.get(model)
        if tier is None:
            raise UnknownModelError(model, list(self._tiers))
        prompt = "\n".join(message.content for message in messages)
        last_user = next(
            (message.content for message in reversed(messages) if message.role == "user"),
            "",
        )
        content = f"[{tier.name}] You said: {last_user}"
        return Completion(
            tier=tier,
            content=content,
            prompt_tokens=count_tokens(prompt),
            completion_tokens=count_tokens(content),
        )
