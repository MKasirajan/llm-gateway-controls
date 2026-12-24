"""The chargeback report groups a month of calls by team and product, exactly."""

from datetime import UTC, datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path

import pytest

from llm_gateway_controls.attribution import Attribution
from llm_gateway_controls.call_log import CallLog, CallRecord
from llm_gateway_controls.chargeback import Month, build_report, chargeback

DECEMBER = Month(2026, 12)


def record(
    team: str,
    product: str,
    cost: str,
    *,
    at: datetime = datetime(2026, 12, 10, 12, tzinfo=UTC),
    tokens: tuple[int, int] = (100, 50),
    cache_hit: bool = False,
) -> CallRecord:
    return CallRecord(
        created_at=at,
        attribution=Attribution(team=team, product=product, use_case="faq"),
        requested_model="economy",
        route="economy",
        prompt_tokens=tokens[0],
        completion_tokens=tokens[1],
        latency_ms=12.0,
        cost_usd=Decimal(cost),
        cache_hit=cache_hit,
    )


def test_month_parses_and_knows_its_bounds() -> None:
    month = Month.parse("2026-12")
    assert str(month) == "2026-12"
    assert month.start == datetime(2026, 12, 1, tzinfo=UTC)
    assert month.end == datetime(2027, 1, 1, tzinfo=UTC)
    assert datetime(2026, 12, 31, 23, 59, 59, tzinfo=UTC) in month
    assert month.end not in month


@pytest.mark.parametrize("text", ["2026-13", "2026-00", "Dec 2026", "2026-1", ""])
def test_month_rejects_bad_input(text: str) -> None:
    with pytest.raises(ValueError, match="Month"):
        Month.parse(text)


def test_report_groups_by_team_and_product_with_subtotals() -> None:
    records = [
        record("support", "help-centre", "0.10"),
        record("support", "help-centre", "0.20", tokens=(10, 5)),
        record("support", "returns-bot", "0.05"),
        record("claims", "triage", "1.00"),
        record("support", "help-centre", "0", cache_hit=True),
    ]
    report = build_report(records, DECEMBER)

    assert [(line.team, line.product) for line in report.lines] == [
        ("claims", "triage"),
        ("support", "help-centre"),
        ("support", "returns-bot"),
    ]
    help_centre = report.lines[1]
    assert help_centre.calls == 3
    assert help_centre.cache_hits == 1
    assert help_centre.total_tokens == 150 + 15 + 150
    assert help_centre.cost_usd == Decimal("0.30")

    assert {total.team: total.cost_usd for total in report.team_totals} == {
        "claims": Decimal("1.00"),
        "support": Decimal("0.35"),
    }
    assert report.total.calls == 5
    assert report.total.cost_usd == Decimal("1.35")


def test_report_counts_only_the_month_in_utc() -> None:
    ist = timezone(timedelta(hours=5, minutes=30))
    records = [
        record("support", "help-centre", "1", at=datetime(2026, 11, 30, 23, 59, tzinfo=UTC)),
        record("support", "help-centre", "2", at=datetime(2026, 12, 1, 0, 0, tzinfo=UTC)),
        # 1 Jan 2027 at 03:00 in India is still 31 Dec 2026 in UTC.
        record("support", "help-centre", "4", at=datetime(2027, 1, 1, 3, 0, tzinfo=ist)),
        record("support", "help-centre", "8", at=datetime(2027, 1, 1, 0, 0, tzinfo=UTC)),
    ]
    assert build_report(records, DECEMBER).total.cost_usd == Decimal(6)


def test_sums_stay_exact_over_many_small_calls() -> None:
    records = [record("support", "help-centre", "0.0000001") for _ in range(1000)]
    assert build_report(records, DECEMBER).total.cost_usd == Decimal("0.0001")


def test_table_shows_lines_subtotals_and_total() -> None:
    report = build_report(
        [record("support", "help-centre", "0.123456"), record("claims", "triage", "2")],
        DECEMBER,
    )
    table = report.to_table()
    assert table.startswith("Chargeback for 2026-12 (UTC)")
    lines = table.splitlines()
    assert lines[2].split() == [
        *("team", "product", "calls", "cache", "hits", "tokens", "cost", "(USD)")
    ]
    body = [line.split() for line in lines[4:] if not line.startswith("-")]
    assert body == [
        ["claims", "triage", "1", "0", "150", "2.0000"],
        ["claims", "(team", "total)", "1", "0", "150", "2.0000"],
        ["support", "help-centre", "1", "0", "150", "0.1235"],
        ["support", "(team", "total)", "1", "0", "150", "0.1235"],
        ["TOTAL", "2", "0", "300", "2.1235"],
    ]


def test_empty_month_says_so() -> None:
    table = build_report([], DECEMBER).to_table()
    assert "No calls were logged this month." in table
    assert table.splitlines()[-1].split() == ["TOTAL", "0", "0", "0", "0.0000"]


def test_csv_keeps_exact_costs() -> None:
    report = build_report([record("support", "help-centre", "0.00012345")], DECEMBER)
    assert report.to_csv().splitlines() == [
        "month,team,product,calls,cache_hits,prompt_tokens,completion_tokens,cost_usd",
        "2026-12,support,help-centre,1,0,100,50,0.00012345",
    ]


def test_chargeback_reads_the_call_log(tmp_path: Path) -> None:
    log = CallLog(tmp_path / "calls.db")
    log.append(record("support", "help-centre", "0.25"))
    log.append(record("support", "help-centre", "0.75", at=datetime(2026, 11, 3, tzinfo=UTC)))
    assert chargeback(log.path, DECEMBER).total.cost_usd == Decimal("0.25")
    assert chargeback(log.path, Month(2026, 11)).total.cost_usd == Decimal("0.75")


def test_chargeback_without_a_log_reports_nothing_and_creates_no_file(tmp_path: Path) -> None:
    missing = tmp_path / "nothing-yet.db"
    assert chargeback(missing, DECEMBER).total.calls == 0
    assert not missing.exists()
