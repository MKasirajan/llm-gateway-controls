"""The README walkthrough, call for call, so the documented output stays true."""

from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient

from llm_gateway_controls.app import create_app
from llm_gateway_controls.budgets import load_budgets
from llm_gateway_controls.call_log import CallLog
from llm_gateway_controls.chargeback import Month, chargeback

EXAMPLE = Path(__file__).resolve().parents[1] / "examples" / "walkthrough-budgets.yaml"
NOW = datetime(2026, 12, 27, 14, 0, tzinfo=UTC)


def chat(model: str, content: str) -> dict[str, Any]:
    return {"model": model, "messages": [{"role": "user", "content": content}]}


def headers(team: str, product: str, use_case: str) -> dict[str, str]:
    return {"X-Team": team, "X-Product": product, "X-Use-Case": use_case}


def test_the_readme_walkthrough(tmp_path: Path) -> None:
    db = tmp_path / "gateway.db"
    client = TestClient(
        create_app(call_log=CallLog(db), budgets=load_budgets(EXAMPLE), clock=lambda: NOW)
    )

    # 1. An unattributed call is refused before any tokens are spent.
    refused = client.post("/v1/chat", json=chat("economy", "Where is my parcel?"))
    assert refused.status_code == 400
    assert "X-Team, X-Product, X-Use-Case" in refused.json()["detail"]

    # 2. An attributed call goes through and is logged.
    parcel = client.post(
        "/v1/chat",
        json=chat("economy", "Where is my parcel?"),
        headers=headers("support", "help-centre", "parcel-tracking"),
    )
    assert parcel.status_code == 200
    assert parcel.headers["X-Call-Id"] == "1"
    assert parcel.json()["usage"]["cost_usd"] == 0.0000175

    # 3. Premium calls: the first is quiet, the next three carry a warning.
    policy = chat("premium", "Summarise the returns policy for a customer.")
    returns_bot = headers("support", "returns-bot", "policy-summary")
    warnings = []
    for _ in range(4):
        response = client.post("/v1/chat", json=policy, headers=returns_bot)
        assert response.status_code == 200
        assert response.json()["usage"]["cost_usd"] == 0.000295
        warnings.append(response.headers.get("X-Budget-Warning"))
    assert warnings[0] is None
    assert warnings[3] == (
        "team 'support' has spent $0.0011975 this month (soft limit $0.0005, hard limit $0.001)"
    )

    # 4. Past the hard limit the next call is blocked until the month rolls over.
    blocked = client.post("/v1/chat", json=policy, headers=returns_bot)
    assert blocked.status_code == 429
    assert "Calls resume on 2027-01-01 (UTC)" in blocked.json()["detail"]

    # Another team is unaffected by support's budget.
    claims = client.post(
        "/v1/chat",
        json=chat("economy", "A customer reports a cracked phone screen."),
        headers=headers("claims", "triage", "first-notice"),
    )
    assert claims.status_code == 200

    # 5. The chargeback shows who spent what; the blocked call cost nothing.
    report = chargeback(db, Month(2026, 12)).to_csv().splitlines()
    assert report[1:] == [
        "2026-12,claims,triage,1,0,11,16,0.0000295",
        "2026-12,support,help-centre,1,0,5,10,0.0000175",
        "2026-12,support,returns-bot,4,0,44,64,0.001180",
    ]
