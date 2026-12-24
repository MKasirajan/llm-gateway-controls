"""``gateway chargeback`` prints the month's spend from the call log."""

from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path

import pytest

from llm_gateway_controls.attribution import Attribution
from llm_gateway_controls.call_log import CallLog, CallRecord
from llm_gateway_controls.cli import main


def log_with_calls(path: Path) -> CallLog:
    log = CallLog(path)
    for team, product, cost, day in [
        ("support", "help-centre", "0.40", datetime(2026, 12, 2, tzinfo=UTC)),
        ("claims", "triage", "1.10", datetime(2026, 12, 5, tzinfo=UTC)),
        ("support", "help-centre", "9.99", datetime(2026, 11, 28, tzinfo=UTC)),
    ]:
        log.append(
            CallRecord(
                created_at=day,
                attribution=Attribution(team=team, product=product, use_case="faq"),
                requested_model="economy",
                route="economy",
                prompt_tokens=20,
                completion_tokens=10,
                latency_ms=5.0,
                cost_usd=Decimal(cost),
            )
        )
    return log


def test_chargeback_prints_a_table_for_the_month(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    log = log_with_calls(tmp_path / "calls.db")
    assert main(["chargeback", "--month", "2026-12", "--db", str(log.path)]) == 0
    out = capsys.readouterr().out
    assert out.startswith("Chargeback for 2026-12 (UTC)")
    assert out.splitlines()[-1].split() == ["TOTAL", "2", "0", "60", "1.5000"]


def test_chargeback_csv(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    log = log_with_calls(tmp_path / "calls.db")
    main(["chargeback", "--month", "2026-11", "--db", str(log.path), "--format", "csv"])
    assert capsys.readouterr().out.splitlines()[1:] == [
        "2026-11,support,help-centre,1,0,20,10,9.99"
    ]


def test_chargeback_defaults_to_this_month_and_gateway_db(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    log = log_with_calls(tmp_path / "calls.db")
    monkeypatch.setenv("GATEWAY_DB", str(log.path))
    main(["chargeback"], clock=lambda: datetime(2026, 11, 15, tzinfo=UTC))
    out = capsys.readouterr().out
    assert out.startswith("Chargeback for 2026-11 (UTC)")
    assert out.splitlines()[-1].split()[-1] == "9.9900"


def test_a_bad_month_is_a_usage_error(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as exit_info:
        main(["chargeback", "--month", "December"])
    assert exit_info.value.code == 2
    assert "Month must look like 2026-12" in capsys.readouterr().err
