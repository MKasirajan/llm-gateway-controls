"""Soft limits warn, hard limits block with a 429."""

from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from llm_gateway_controls.app import create_app
from llm_gateway_controls.attribution import Attribution
from llm_gateway_controls.budgets import BudgetConfig, Limit
from llm_gateway_controls.call_log import CallLog, CallRecord

HEADERS = {"X-Team": "support", "X-Product": "help-centre", "X-Use-Case": "parcel-tracking"}
SUPPORT = Attribution("support", "help-centre", "parcel-tracking")
NOW = datetime(2026, 12, 21, 10, 0, tzinfo=UTC)
BODY: dict[str, Any] = {"model": "economy", "messages": [{"role": "user", "content": "x" * 40}]}
BUDGETS = BudgetConfig(
    teams={"support": Limit(soft_usd=Decimal(40), hard_usd=Decimal(50))},
    products={"help-centre": Limit(hard_usd=Decimal(100))},
)


@pytest.fixture
def log(tmp_path: Path) -> CallLog:
    return CallLog(tmp_path / "calls.db")


def spent(log: CallLog, cost: str, attribution: Attribution = SUPPORT, at: datetime = NOW) -> None:
    """Pretend earlier calls already spent ``cost``."""
    log.append(
        CallRecord(
            created_at=at,
            attribution=attribution,
            requested_model="economy",
            route="economy",
            prompt_tokens=1,
            completion_tokens=1,
            latency_ms=1.0,
            cost_usd=Decimal(cost),
        )
    )


def client_for(log: CallLog, headers: dict[str, str] | None = None) -> TestClient:
    gateway = create_app(call_log=log, budgets=BUDGETS, clock=lambda: NOW)
    return TestClient(gateway, headers={**HEADERS, **(headers or {})})


def test_under_the_soft_limit_there_is_no_warning(log: CallLog) -> None:
    spent(log, "10")
    response = client_for(log).post("/v1/chat", json=BODY)
    assert response.status_code == 200
    assert "X-Budget-Warning" not in response.headers


def test_over_the_soft_limit_the_call_goes_ahead_with_a_warning(log: CallLog) -> None:
    spent(log, "45")
    response = client_for(log).post("/v1/chat", json=BODY)
    assert response.status_code == 200
    warning = response.headers["X-Budget-Warning"]
    assert warning.startswith("team 'support' has spent $45.00 this month")
    assert "soft limit $40.00, hard limit $50.00" in warning
    assert len(log.records()) == 2


def test_the_call_that_crosses_the_soft_limit_is_warned(log: CallLog) -> None:
    spent(log, "39.99999")  # this call costs $0.0000275, which tips it over
    response = client_for(log).post("/v1/chat", json=BODY)
    assert response.status_code == 200
    assert "team 'support'" in response.headers["X-Budget-Warning"]


def test_at_the_hard_limit_calls_are_refused_with_429(log: CallLog) -> None:
    spent(log, "50")
    response = client_for(log).post("/v1/chat", json=BODY)
    assert response.status_code == 429
    detail = response.json()["detail"]
    assert detail.startswith("Monthly budget exhausted: team 'support' has spent $50.00")
    assert "Calls resume on 2027-01-01 (UTC)" in detail
    # 21 Dec 10:00 to 1 Jan 00:00 is 10 days and 14 hours.
    assert response.headers["Retry-After"] == str((10 * 24 + 14) * 3600)


def test_refused_calls_are_not_logged(log: CallLog) -> None:
    spent(log, "50")
    response = client_for(log).post("/v1/chat", json=BODY)
    assert response.status_code == 429
    assert "X-Call-Id" not in response.headers
    assert len(log.records()) == 1


def test_a_product_budget_blocks_every_team_using_that_product(log: CallLog) -> None:
    spent(log, "100", Attribution("marketing", "help-centre", "faq-drafts"))
    response = client_for(log).post("/v1/chat", json=BODY)
    assert response.status_code == 429
    assert "product 'help-centre' has spent $100.00" in response.json()["detail"]


def test_one_team_over_budget_does_not_block_another(log: CallLog) -> None:
    spent(log, "50")
    client = client_for(log, {"X-Team": "marketing", "X-Product": "campaign-drafts"})
    response = client.post("/v1/chat", json=BODY)
    assert response.status_code == 200
    assert "X-Budget-Warning" not in response.headers


def test_last_months_spend_does_not_count(log: CallLog) -> None:
    spent(log, "500", at=datetime(2026, 11, 30, 23, 0, tzinfo=UTC))
    assert client_for(log).post("/v1/chat", json=BODY).status_code == 200


def test_no_budgets_means_no_limits(log: CallLog, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("GATEWAY_BUDGETS", raising=False)
    spent(log, "1000000")
    client = TestClient(create_app(call_log=log, clock=lambda: NOW), headers=HEADERS)
    assert client.post("/v1/chat", json=BODY).status_code == 200


def test_budgets_load_from_the_environment(
    log: CallLog, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "budgets.yaml"
    path.write_text("teams:\n  support:\n    hard_usd: 5\n", encoding="utf-8")
    monkeypatch.setenv("GATEWAY_BUDGETS", str(path))
    spent(log, "5")
    client = TestClient(create_app(call_log=log, clock=lambda: NOW), headers=HEADERS)
    assert client.post("/v1/chat", json=BODY).status_code == 429
