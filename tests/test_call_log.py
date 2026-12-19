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
