from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from llm_gateway_controls.app import create_app
from llm_gateway_controls.call_log import CallLog
from llm_gateway_controls.providers import MockProvider, ModelTier

HEADERS = {"X-Team": "support", "X-Product": "help-centre", "X-Use-Case": "parcel-tracking"}


@pytest.fixture
def client(tmp_path: Path) -> TestClient:
    return TestClient(create_app(call_log=CallLog(tmp_path / "calls.db")), headers=HEADERS)


def chat_body(model: str = "economy", text: str = "Where is my parcel?") -> dict[str, Any]:
    return {"model": model, "messages": [{"role": "user", "content": text}]}


def test_chat_forwards_to_the_mock_provider(client: TestClient) -> None:
    response = client.post("/v1/chat", json=chat_body())
    assert response.status_code == 200
    body = response.json()
    assert body["model"] == "economy"
    assert body["message"] == {
        "role": "assistant",
        "content": "[economy] You said: Where is my parcel?",
    }


def test_chat_reports_tokens_and_cost(client: TestClient) -> None:
    usage = client.post("/v1/chat", json=chat_body(text="x" * 40)).json()["usage"]
    # prompt: 40 chars -> 10 tokens; reply "[economy] You said: " + 40 x -> 60 chars -> 15 tokens
    assert usage["prompt_tokens"] == 10
    assert usage["completion_tokens"] == 15
    assert usage["total_tokens"] == 25
    # 10 x $0.50/M + 15 x $1.50/M = $0.0000275
    assert usage["cost_usd"] == pytest.approx(0.0000275)


def test_premium_tier_costs_more_for_the_same_prompt(client: TestClient) -> None:
    economy = client.post("/v1/chat", json=chat_body("economy")).json()["usage"]
    premium = client.post("/v1/chat", json=chat_body("premium")).json()["usage"]
    assert premium["cost_usd"] > economy["cost_usd"] * 9


def test_unknown_model_is_a_400_that_names_the_options(client: TestClient) -> None:
    response = client.post("/v1/chat", json=chat_body("frontier-xl"))
    assert response.status_code == 400
    assert "economy, premium" in response.json()["detail"]


@pytest.mark.parametrize(
    "body",
    [
        {"model": "economy", "messages": []},
        {"model": "economy"},
        {"messages": [{"role": "user", "content": "hi"}]},
        {"model": "economy", "messages": [{"role": "robot", "content": "hi"}]},
        {"model": "economy", "messages": [{"role": "user", "content": ""}]},
        {"model": "economy", "messages": [{"role": "user", "content": "hi"}], "extra": 1},
    ],
)
def test_malformed_requests_are_rejected(client: TestClient, body: dict[str, Any]) -> None:
    assert client.post("/v1/chat", json=body).status_code == 422


def test_gateway_uses_the_provider_it_is_given(tmp_path: Path) -> None:
    tier = ModelTier("house", Decimal("1"), Decimal("1"))
    gateway = create_app(MockProvider(tiers=(tier,)), CallLog(tmp_path / "calls.db"))
    client = TestClient(gateway, headers=HEADERS)
    body = client.post("/v1/chat", json=chat_body("house")).json()
    assert body["model"] == "house"
    assert client.post("/v1/chat", json=chat_body("economy")).status_code == 400
