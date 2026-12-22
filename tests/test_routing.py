"""Rules pick the tier; the first match wins; otherwise the caller's choice stands."""

from pathlib import Path

import pytest

from llm_gateway_controls.routing import (
    AUTO,
    NoRouteError,
    Route,
    Router,
    RoutingConfig,
    RoutingConfigError,
    Rule,
    load_routing,
    prompt_tokens,
)
from llm_gateway_controls.schemas import Message

TIERS = ("economy", "premium")
CONFIG = RoutingConfig(
    default_tier="economy",
    rules=(
        Rule(name="contracts", use_cases=frozenset({"contract-review"}), tier="premium"),
        Rule(name="short", max_prompt_tokens=10, tier="economy"),
    ),
)


def ask(chars: int) -> list[Message]:
    """A one-message prompt of ``chars`` characters (four characters per token)."""
    return [Message(role="user", content="x" * chars)]


def test_prompt_tokens_matches_the_mock_providers_count() -> None:
    assert prompt_tokens(ask(40)) == 10
    assert prompt_tokens([Message(role="system", content="abc"), *ask(4)]) == 2  # "abc\nxxxx"


def test_a_short_prompt_is_sent_to_economy_even_if_premium_was_asked_for() -> None:
    route = Router(CONFIG, TIERS).route("premium", "parcel-tracking", ask(40))
    assert route == Route("economy", "rule:short")


def test_a_long_prompt_keeps_the_tier_the_caller_asked_for() -> None:
    route = Router(CONFIG, TIERS).route("premium", "parcel-tracking", ask(44))
    assert route == Route("premium", "requested")


def test_rules_are_tried_in_order() -> None:
    # Both rules match a short contract-review prompt; the first one listed wins.
    route = Router(CONFIG, TIERS).route("economy", "contract-review", ask(4))
    assert route == Route("premium", "rule:contracts")


def test_auto_uses_the_default_tier_when_no_rule_matches() -> None:
    route = Router(CONFIG, TIERS).route(AUTO, "parcel-tracking", ask(400))
    assert route == Route("economy", "default")


def test_auto_without_a_default_or_a_match_is_an_error() -> None:
    with pytest.raises(NoRouteError, match="no default_tier"):
        Router(RoutingConfig(), TIERS).route(AUTO, "parcel-tracking", ask(4))


def test_no_rules_means_every_call_goes_where_it_asked() -> None:
    assert Router(RoutingConfig(), TIERS).route("premium", "any", ask(4)) == Route(
        "premium", "requested"
    )


def test_min_and_max_prompt_tokens_are_inclusive() -> None:
    rule = Rule(name="mid", min_prompt_tokens=5, max_prompt_tokens=10, tier="premium")
    assert [rule.matches("any", tokens) for tokens in (4, 5, 10, 11)] == [
        False,
        True,
        True,
        False,
    ]


def test_a_rule_with_no_conditions_matches_everything() -> None:
    assert Rule(name="all", tier="economy").matches("anything", 1_000_000)


def test_a_rule_naming_an_unknown_tier_is_refused_up_front() -> None:
    config = RoutingConfig(rules=(Rule(name="typo", tier="premum"),))
    with pytest.raises(RoutingConfigError, match=r"unknown tier.*premum"):
        Router(config, TIERS)


def test_an_unknown_default_tier_is_refused_up_front() -> None:
    with pytest.raises(RoutingConfigError, match=r"unknown tier.*large"):
        Router(RoutingConfig(default_tier="large"), TIERS)


def test_rule_names_must_be_unique() -> None:
    with pytest.raises(ValueError, match="unique: short"):
        RoutingConfig(
            rules=(Rule(name="short", tier="economy"), Rule(name="short", tier="premium"))
        )


def test_min_above_max_is_refused() -> None:
    with pytest.raises(ValueError, match="min_prompt_tokens must not be above"):
        Rule(name="bad", min_prompt_tokens=10, max_prompt_tokens=5, tier="economy")


def test_load_routing_reads_the_example_file() -> None:
    config = load_routing(Path(__file__).parent.parent / "examples" / "routing.yaml")
    assert config.default_tier == "economy"
    assert [rule.name for rule in config.rules] == [
        "contract-review-needs-premium",
        "short-prompts-to-economy",
    ]
    Router(config, TIERS)  # every tier it names exists


def test_an_empty_routing_file_means_no_rules(tmp_path: Path) -> None:
    path = tmp_path / "routing.yaml"
    path.write_text("", encoding="utf-8")
    assert load_routing(path) == RoutingConfig()


def test_an_invalid_routing_file_says_which_file(tmp_path: Path) -> None:
    path = tmp_path / "routing.yaml"
    path.write_text("rules:\n  - name: x\n    tier: economy\n    colour: blue\n", encoding="utf-8")
    with pytest.raises(RoutingConfigError, match=r"Invalid routing file .*routing\.yaml"):
        load_routing(path)


def test_a_missing_routing_file_is_a_config_error(tmp_path: Path) -> None:
    with pytest.raises(RoutingConfigError, match="Cannot read routing file"):
        load_routing(tmp_path / "nope.yaml")
