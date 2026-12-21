from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path

import pytest

from llm_gateway_controls.attribution import Attribution
from llm_gateway_controls.call_log import CallLog, CallRecord

WHO = Attribution(team="support", product="help-centre", use_case="parcel-tracking")


def record(**changes: object) -> CallRecord:
    fields: dict[str, object] = {
        "created_at": datetime(2026, 12, 19, 9, 30, tzinfo=UTC),
        "attribution": WHO,
        "requested_model": "economy",
        "route": "economy",
        "prompt_tokens": 10,
        "completion_tokens": 15,
        "latency_ms": 12.5,
        "cost_usd": Decimal("0.0000275"),
        "cache_hit": False,
    }
    fields.update(changes)
    return CallRecord(**fields)  # type: ignore[arg-type]


def test_nothing_is_written_until_the_first_call(tmp_path: Path) -> None:
    path = tmp_path / "calls.db"
    CallLog(path)
    assert not path.exists()


def test_round_trips_a_record_exactly(tmp_path: Path) -> None:
    log = CallLog(tmp_path / "calls.db")
    original = record()
    assert log.append(original) == 1
    assert log.records() == [original]


def test_row_ids_increase_and_records_come_back_in_order(tmp_path: Path) -> None:
    log = CallLog(tmp_path / "calls.db")
    first, second = record(route="economy"), record(route="premium", cache_hit=True)
    assert [log.append(first), log.append(second)] == [1, 2]
    assert log.records() == [first, second]


def test_costs_sum_exactly_across_many_calls(tmp_path: Path) -> None:
    log = CallLog(tmp_path / "calls.db")
    for _ in range(1_000):
        log.append(record(cost_usd=Decimal("0.0000001")))
    assert sum(r.cost_usd for r in log.records()) == Decimal("0.0001")


def test_log_survives_reopening(tmp_path: Path) -> None:
    path = tmp_path / "calls.db"
    CallLog(path).append(record())
    assert len(CallLog(path).records()) == 1


def test_rejects_naive_timestamps(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="timezone-aware"):
        CallLog(tmp_path / "calls.db").append(record(created_at=datetime(2026, 12, 19, 9, 30)))


def test_total_tokens() -> None:
    assert record().total_tokens == 25


def test_spend_is_zero_and_creates_no_file_before_any_call(tmp_path: Path) -> None:
    log = CallLog(tmp_path / "calls.db")
    assert log.spend(since=datetime(2026, 12, 1, tzinfo=UTC)) == Decimal(0)
    assert not (tmp_path / "calls.db").exists()


def test_spend_sums_exactly_and_filters_by_time_team_and_product(tmp_path: Path) -> None:
    log = CallLog(tmp_path / "calls.db")
    december = datetime(2026, 12, 1, tzinfo=UTC)
    rows = [
        ("support", "help-centre", "0.1", datetime(2026, 12, 5, tzinfo=UTC)),
        ("support", "help-centre", "0.2", datetime(2026, 12, 6, tzinfo=UTC)),
        ("support", "returns-bot", "1", datetime(2026, 12, 7, tzinfo=UTC)),
        ("marketing", "help-centre", "10", datetime(2026, 12, 8, tzinfo=UTC)),
        ("support", "help-centre", "100", datetime(2026, 11, 30, 23, 59, tzinfo=UTC)),
    ]
    for team, product, cost, at in rows:
        log.append(
            CallRecord(
                created_at=at,
                attribution=Attribution(team, product, "any"),
                requested_model="economy",
                route="economy",
                prompt_tokens=1,
                completion_tokens=1,
                latency_ms=1.0,
                cost_usd=Decimal(cost),
            )
        )
    assert log.spend(since=december) == Decimal("11.3")
    assert log.spend(since=december, team="support") == Decimal("1.3")
    assert log.spend(since=december, product="help-centre") == Decimal("10.3")
    assert log.spend(since=december, team="support", product="help-centre") == Decimal("0.3")


def test_spend_needs_an_aware_start(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="timezone-aware"):
        CallLog(tmp_path / "calls.db").spend(since=datetime(2026, 12, 1))
