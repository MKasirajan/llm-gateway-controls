from decimal import Decimal

import pytest

from llm_gateway_controls.providers import (
    ECONOMY,
    PREMIUM,
    MockProvider,
    ModelTier,
    UnknownModelError,
    count_tokens,
)
from llm_gateway_controls.schemas import Message


def user(text: str) -> Message:
    return Message(role="user", content=text)


@pytest.mark.parametrize(
    ("text", "tokens"),
    [("", 1), ("abc", 1), ("abcd", 1), ("abcde", 2), ("x" * 400, 100)],
)
def test_count_tokens_is_one_per_four_characters_rounded_up(text: str, tokens: int) -> None:
    assert count_tokens(text) == tokens


def test_tier_cost_is_priced_per_million_tokens() -> None:
    tier = ModelTier("t", Decimal("2"), Decimal("10"))
    # 1,000 in at $2/M + 500 out at $10/M = $0.002 + $0.005
    assert tier.cost(1_000, 500) == Decimal("0.007")


def test_premium_costs_ten_times_economy_for_the_same_tokens() -> None:
    assert PREMIUM.cost(1_000, 1_000) == 10 * ECONOMY.cost(1_000, 1_000)


def test_mock_provider_is_deterministic() -> None:
    provider = MockProvider()
    messages = [user("Where is my parcel?")]
    assert provider.complete("economy", messages) == provider.complete("economy", messages)


def test_mock_provider_reply_names_the_tier_and_echoes_the_last_user_message() -> None:
    messages = [
        Message(role="system", content="Be brief."),
        user("first"),
        Message(role="assistant", content="ok"),
        user("second"),
    ]
    completion = MockProvider().complete("premium", messages)
    assert completion.content == "[premium] You said: second"
    assert completion.tier is PREMIUM


def test_mock_provider_counts_tokens_for_prompt_and_reply() -> None:
    completion = MockProvider().complete("economy", [user("x" * 40)])
    assert completion.prompt_tokens == 10
    assert completion.completion_tokens == count_tokens(completion.content)
    assert completion.cost_usd == ECONOMY.cost(
        completion.prompt_tokens, completion.completion_tokens
    )


def test_unknown_model_lists_what_is_available() -> None:
    with pytest.raises(UnknownModelError, match="Available: economy, premium"):
        MockProvider().complete("gpt-unknown", [user("hi")])


def test_mock_provider_rejects_bad_tier_lists() -> None:
    with pytest.raises(ValueError, match="at least one"):
        MockProvider(tiers=())
    with pytest.raises(ValueError, match="unique"):
        MockProvider(tiers=(ECONOMY, ECONOMY))
