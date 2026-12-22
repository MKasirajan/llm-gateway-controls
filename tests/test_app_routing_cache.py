"""Routing and caching change what a call costs, and the log shows why."""

from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from llm_gateway_controls.app import create_app
from llm_gateway_controls.cache import PromptCache
from llm_gateway_controls.call_log import CallLog
from llm_gateway_controls.providers import ECONOMY, PREMIUM, ModelTier, count_tokens
from llm_gateway_controls.routing import RoutingConfig, Rule

HEADERS = {"X-Team": "support", "X-Product": "help-centre", "X-Use-Case": "parcel-tracking"}
SHORT = "Where is my parcel?"  # 19 characters: 5 prompt tokens
ROUTING = RoutingConfig(
    default_tier="economy",
    rules=(
        Rule(name="contracts", use_cases=frozenset({"contract-review"}), tier="premium"),
        Rule(name="short", max_prompt_tokens=50, tier="economy"),
    ),
)


def body(model: str = "premium", text: str = SHORT) -> dict[str, Any]:
    return {"model": model, "messages": [{"role": "user", "content": text}]}


def reply_cost(tier: ModelTier, text: str = SHORT) -> Decimal:
    """What the mock provider charges for one fresh call with ``text``."""
    return tier.cost(count_tokens(text), count_tokens(f"[{tier.name}] You said: {text}"))


@pytest.fixture
def log(tmp_path: Path) -> CallLog:
    return CallLog(tmp_path / "calls.db")


@pytest.fixture(autouse=True)
def _no_env_config(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in ("GATEWAY_BUDGETS", "GATEWAY_ROUTING", "GATEWAY_CACHE_TTL_SECONDS"):
        monkeypatch.delenv(name, raising=False)


def client(log: CallLog, **kwargs: Any) -> TestClient:
    return TestClient(create_app(call_log=log, **kwargs), headers=HEADERS)


def test_routing_a_short_prompt_to_economy_cuts_its_cost(log: CallLog) -> None:
    unrouted = client(log).post("/v1/chat", json=body()).json()
    routed_response = client(log, routing=ROUTING).post("/v1/chat", json=body())
    routed = routed_response.json()

    assert unrouted["model"] == "premium"
    assert routed["model"] == "economy"
    assert routed_response.headers["X-Route"] == "economy"
    assert routed_response.headers["X-Route-Reason"] == "rule:short"
    assert Decimal(str(unrouted["usage"]["cost_usd"])) == reply_cost(PREMIUM)
    assert Decimal(str(routed["usage"]["cost_usd"])) == reply_cost(ECONOMY)
    assert reply_cost(PREMIUM) == 10 * reply_cost(ECONOMY)

    first, second = log.records()
    assert (first.requested_model, first.route) == ("premium", "premium")
    assert (second.requested_model, second.route) == ("premium", "economy")
    assert second.cost_usd == reply_cost(ECONOMY)


def test_a_use_case_rule_sends_short_prompts_to_premium_too(log: CallLog) -> None:
    response = client(log, routing=ROUTING).post(
        "/v1/chat", json=body("economy"), headers={"X-Use-Case": "contract-review"}
    )
    assert response.json()["model"] == "premium"
    assert response.headers["X-Route-Reason"] == "rule:contracts"


def test_auto_lets_the_gateway_choose(log: CallLog) -> None:
    response = client(log, routing=ROUTING).post("/v1/chat", json=body("auto", "x" * 400))
    assert response.status_code == 200
    assert response.json()["model"] == "economy"
    assert response.headers["X-Route-Reason"] == "default"
    assert log.records()[0].requested_model == "auto"


def test_auto_with_nothing_to_decide_is_a_400_and_not_logged(log: CallLog) -> None:
    response = client(log).post("/v1/chat", json=body("auto"))
    assert response.status_code == 400
    assert "no default_tier" in response.json()["detail"]
    assert log.records() == []


def test_a_repeated_prompt_is_served_from_cache_at_zero_cost(log: CallLog) -> None:
    gateway = client(log, cache=PromptCache(300))
    first = gateway.post("/v1/chat", json=body())
    second = gateway.post("/v1/chat", json=body())

    assert first.headers["X-Cache"] == "miss"
    assert second.headers["X-Cache"] == "hit"
    assert second.json()["message"] == first.json()["message"]
    assert first.json()["usage"]["cost_usd"] > 0
    assert second.json()["usage"]["cost_usd"] == 0

    miss, hit = log.records()
    assert (miss.cache_hit, hit.cache_hit) == (False, True)
    assert hit.cost_usd == 0
    assert hit.total_tokens == miss.total_tokens  # tokens describe the reply that was served


def test_ten_identical_calls_cost_the_same_as_one(log: CallLog) -> None:
    gateway = client(log, cache=PromptCache(300))
    for _ in range(10):
        assert gateway.post("/v1/chat", json=body()).status_code == 200
    records = log.records()
    assert [record.cache_hit for record in records] == [False] + [True] * 9
    assert sum(record.cost_usd for record in records) == reply_cost(PREMIUM)


def test_routing_and_caching_together(log: CallLog) -> None:
    gateway = client(log, routing=ROUTING, cache=PromptCache(300))
    gateway.post("/v1/chat", json=body("premium"))
    # Asked for economy this time, but routed to the same tier with the same prompt: a hit.
    response = gateway.post("/v1/chat", json=body("economy"))
    assert response.headers["X-Cache"] == "hit"
    assert sum(record.cost_usd for record in log.records()) == reply_cost(ECONOMY)


def test_a_different_tier_or_team_is_a_miss(log: CallLog) -> None:
    gateway = client(log, cache=PromptCache(300))
    gateway.post("/v1/chat", json=body("premium"))
    assert gateway.post("/v1/chat", json=body("economy")).headers["X-Cache"] == "miss"
    other_team = gateway.post("/v1/chat", json=body("premium"), headers={"X-Team": "marketing"})
    assert other_team.headers["X-Cache"] == "miss"


def test_an_expired_entry_is_paid_for_again(log: CallLog) -> None:
    now = [0.0]
    gateway = client(log, cache=PromptCache(60, clock=lambda: now[0]))
    gateway.post("/v1/chat", json=body())
    now[0] = 60.0
    assert gateway.post("/v1/chat", json=body()).headers["X-Cache"] == "miss"
    assert sum(record.cost_usd for record in log.records()) == 2 * reply_cost(PREMIUM)


def test_without_a_cache_there_is_no_cache_header(log: CallLog) -> None:
    response = client(log).post("/v1/chat", json=body())
    assert "X-Cache" not in response.headers
    assert response.headers["X-Route-Reason"] == "requested"


def test_routing_and_cache_load_from_the_environment(
    log: CallLog, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "routing.yaml"
    path.write_text("rules:\n  - name: all-economy\n    tier: economy\n", encoding="utf-8")
    monkeypatch.setenv("GATEWAY_ROUTING", str(path))
    monkeypatch.setenv("GATEWAY_CACHE_TTL_SECONDS", "120")
    gateway = client(log)
    first = gateway.post("/v1/chat", json=body())
    second = gateway.post("/v1/chat", json=body())
    assert first.json()["model"] == "economy"
    assert (first.headers["X-Cache"], second.headers["X-Cache"]) == ("miss", "hit")
