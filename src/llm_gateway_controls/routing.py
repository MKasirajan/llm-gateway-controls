"""Rule-based routing: the gateway, not the caller, decides which model tier answers.

Rules are read from a YAML file and tried in order; the first rule that matches
picks the tier::

    default_tier: economy        # used when a caller asks for model "auto"
    rules:
      - name: claims-need-premium
        use_cases: [claims-review]
        tier: premium
      - name: short-prompts-to-economy
        max_prompt_tokens: 200
        tier: economy

A rule matches when every condition it sets holds: the call's use case is in
``use_cases`` and the prompt is within ``min_prompt_tokens`` / ``max_prompt_tokens``.
A rule with no conditions matches everything, so it only makes sense last.

When no rule matches, the call goes to the tier the caller asked for. A caller may
also ask for ``"auto"`` to leave the choice to the gateway entirely; if no rule
matches then, ``default_tier`` answers.

Prompt length is estimated before the call with the same rough count the mock
provider uses, so routing never needs a round trip to the model.
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Final, Self

import yaml
from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator

from llm_gateway_controls.providers import count_tokens
from llm_gateway_controls.schemas import Message

AUTO: Final = "auto"


class RoutingConfigError(ValueError):
    """Raised when a routing file cannot be read, does not validate or names unknown tiers."""


class NoRouteError(LookupError):
    """Raised when a caller asks for ``"auto"`` and nothing decides the tier."""

    def __init__(self) -> None:
        super().__init__(
            f"Model {AUTO!r} was requested but no routing rule matched and no default_tier "
            "is configured. Ask for a model tier by name, or add a default_tier."
        )


class Rule(BaseModel):
    """One routing rule: conditions on the call, and the tier to send it to."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    name: str = Field(min_length=1)
    tier: str = Field(min_length=1)
    use_cases: frozenset[str] | None = Field(default=None, min_length=1)
    min_prompt_tokens: int | None = Field(default=None, ge=0)
    max_prompt_tokens: int | None = Field(default=None, ge=0)

    @model_validator(mode="after")
    def _check(self) -> Self:
        if (
            self.min_prompt_tokens is not None
            and self.max_prompt_tokens is not None
            and self.min_prompt_tokens > self.max_prompt_tokens
        ):
            raise ValueError("min_prompt_tokens must not be above max_prompt_tokens")
        return self

    def matches(self, use_case: str, prompt_tokens: int) -> bool:
        if self.use_cases is not None and use_case not in self.use_cases:
            return False
        if self.min_prompt_tokens is not None and prompt_tokens < self.min_prompt_tokens:
            return False
        return self.max_prompt_tokens is None or prompt_tokens <= self.max_prompt_tokens


class RoutingConfig(BaseModel):
    """Every routing rule, in the order they are tried."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    default_tier: str | None = Field(default=None, min_length=1)
    rules: tuple[Rule, ...] = ()

    @model_validator(mode="after")
    def _unique_names(self) -> Self:
        names = [rule.name for rule in self.rules]
        duplicates = sorted({name for name in names if names.count(name) > 1})
        if duplicates:
            raise ValueError(f"rule names must be unique: {', '.join(duplicates)}")
        return self

    def tiers_used(self) -> set[str]:
        """Every tier the config can route to."""
        used = {rule.tier for rule in self.rules}
        if self.default_tier is not None:
            used.add(self.default_tier)
        return used


def load_routing(path: str | Path) -> RoutingConfig:
    """Read and validate a routing file. An empty file means no rules."""
    try:
        raw = yaml.safe_load(Path(path).read_text(encoding="utf-8"))
    except (OSError, yaml.YAMLError) as error:
        raise RoutingConfigError(f"Cannot read routing file {path}: {error}") from error
    try:
        return RoutingConfig.model_validate(raw or {})
    except ValidationError as error:
        raise RoutingConfigError(f"Invalid routing file {path}:\n{error}") from error


@dataclass(frozen=True, slots=True)
class Route:
    """Where a call goes, and why."""

    tier: str
    reason: str


def prompt_tokens(messages: Sequence[Message]) -> int:
    """Estimated prompt size, counted the same way the mock provider counts it."""
    return count_tokens("\n".join(message.content for message in messages))


class Router:
    """Applies a :class:`RoutingConfig` to each call."""

    def __init__(self, config: RoutingConfig, available_tiers: Iterable[str]) -> None:
        available = set(available_tiers)
        unknown = sorted(config.tiers_used() - available)
        if unknown:
            raise RoutingConfigError(
                f"Routing names unknown tier(s): {', '.join(unknown)}. "
                f"Available: {', '.join(sorted(available))}."
            )
        self.config = config

    def route(self, requested_model: str, use_case: str, messages: Sequence[Message]) -> Route:
        """Pick the tier for one call. The first matching rule wins."""
        tokens = prompt_tokens(messages)
        for rule in self.config.rules:
            if rule.matches(use_case, tokens):
                return Route(rule.tier, f"rule:{rule.name}")
        if requested_model != AUTO:
            return Route(requested_model, "requested")
        if self.config.default_tier is not None:
            return Route(self.config.default_tier, "default")
        raise NoRouteError
