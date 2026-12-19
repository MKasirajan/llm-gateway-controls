"""The gateway refuses unattributed calls and logs every call it forwards."""

from collections.abc import Callable, Iterator
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from llm_gateway_controls.app import create_app
from llm_gateway_controls.attribution import Attribution
from llm_gateway_controls.call_log import CallLog

HEADERS = {"X-Team": "support", "X-Product": "help-centre", "X-Use-Case": "parcel-tracking"}
NOW = datetime(2026, 12, 19, 9, 30, tzinfo=UTC)
BODY: dict[str, Any] = {"model": "economy", "messages": [{"role": "user", "content": "x" * 40}]}


def ticking_timer(step_seconds: float) -> Callable[[], float]:
    """A fake perf_counter that advances by ``step_seconds`` each time it is read."""
    ticks: Iterator[int] = iter(range(1_000_000))
    return lambda: next(ticks) * step_seconds


@pytest.fixture
def log(tmp_path: Path) -> CallLog:
    return CallLog(tmp_path / "calls.db")


@pytest.fixture
def client(log: CallLog) -> TestClient:
    gateway = create_app(call_log=log, timer=ticking_timer(0.25), clock=lambda: NOW)
    return TestClient(gateway, headers=HEADERS)


def test_a_forwarded_call_writes_one_complete_log_row(client: TestClient, log: CallLog) -> None:
    response = client.post("/v1/chat", json=BODY)
    assert response.status_code == 200
    assert response.headers["X-Call-Id"] == "1"

    [row] = log.records()
    assert row.created_at == NOW
    assert row.attribution == Attribution("support", "help-centre", "parcel-tracking")
    assert row.requested_model == "economy"
    assert row.route == "economy"
    assert row.prompt_tokens == 10
    assert row.completion_tokens == 15
    assert row.latency_ms == pytest.approx(250.0)
    assert row.cost_usd == Decimal("0.0000275")
    assert row.cache_hit is False


def test_logged_cost_matches_what_the_caller_was_told(client: TestClient, log: CallLog) -> None:
    usage = client.post("/v1/chat", json=BODY).json()["usage"]
    [row] = log.records()
    assert float(row.cost_usd) == pytest.approx(usage["cost_usd"])
    assert row.total_tokens == usage["total_tokens"]


def test_each_call_gets_its_own_row(client: TestClient, log: CallLog) -> None:
    ids = [client.post("/v1/chat", json=BODY).headers["X-Call-Id"] for _ in range(3)]
    assert ids == ["1", "2", "3"]
    assert len(log.records()) == 3


@pytest.mark.parametrize("dropped", ["X-Team", "X-Product", "X-Use-Case"])
def test_unattributed_calls_are_refused_and_not_logged(
    log: CallLog, dropped: str, tmp_path: Path
) -> None:
    headers = {name: value for name, value in HEADERS.items() if name != dropped}
    client = TestClient(create_app(call_log=log), headers=headers)
    response = client.post("/v1/chat", json=BODY)
    assert response.status_code == 400
    assert dropped in response.json()["detail"]
    assert "X-Call-Id" not in response.headers
    assert not (tmp_path / "calls.db").exists()


def test_refusal_lists_every_missing_header(log: CallLog) -> None:
    response = TestClient(create_app(call_log=log)).post("/v1/chat", json=BODY)
    assert response.status_code == 400
    assert "X-Team, X-Product, X-Use-Case" in response.json()["detail"]


def test_header_names_are_case_insensitive(log: CallLog) -> None:
    headers = {name.lower(): value for name, value in HEADERS.items()}
    client = TestClient(create_app(call_log=log), headers=headers)
    assert client.post("/v1/chat", json=BODY).status_code == 200
    assert log.records()[0].attribution.team == "support"


def test_unknown_model_is_not_logged(client: TestClient, log: CallLog, tmp_path: Path) -> None:
    response = client.post("/v1/chat", json={**BODY, "model": "frontier-xl"})
    assert response.status_code == 400
    assert not (tmp_path / "calls.db").exists()


def test_default_log_path_comes_from_the_environment(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "from-env.db"
    monkeypatch.setenv("GATEWAY_DB", str(path))
    client = TestClient(create_app(), headers=HEADERS)
    assert client.post("/v1/chat", json=BODY).status_code == 200
    assert len(CallLog(path).records()) == 1
