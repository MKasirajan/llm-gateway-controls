from datetime import UTC, datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path

import pytest

from llm_gateway_controls.attribution import Attribution
from llm_gateway_controls.budgets import (
    BudgetConfig,
    BudgetConfigError,
    Budgets,
    BudgetStatus,
    Limit,
    load_budgets,
    month_start,
    next_month_start,
)
from llm_gateway_controls.call_log import CallLog, CallRecord

EXAMPLE = Path(__file__).resolve().parents[1] / "examples" / "budgets.yaml"
NOW = datetime(2026, 12, 21, 10, 0, tzinfo=UTC)
SUPPORT = Attribution("support", "help-centre", "parcel-tracking")


def record(attribution: Attribution, cost: str, at: datetime = NOW) -> CallRecord:
    return CallRecord(
        created_at=at,
        attribution=attribution,
        requested_model="economy",
        route="economy",
        prompt_tokens=10,
        completion_tokens=10,
        latency_ms=1.0,
        cost_usd=Decimal(cost),
    )


def test_a_limit_needs_at_least_one_value() -> None:
    with pytest.raises(ValueError, match="soft_usd, hard_usd or both"):
        Limit()


def test_soft_must_not_exceed_hard() -> None:
    with pytest.raises(ValueError, match="soft_usd must not be above hard_usd"):
        Limit(soft_usd=Decimal(60), hard_usd=Decimal(50))


@pytest.mark.parametrize("amount", ["0", "-5"])
def test_limits_must_be_positive(amount: str) -> None:
    with pytest.raises(ValueError):
        Limit(hard_usd=Decimal(amount))


def test_soft_equal_to_hard_is_allowed() -> None:
    assert Limit(soft_usd=Decimal(50), hard_usd=Decimal(50)).soft_usd == Decimal(50)


def test_example_file_loads() -> None:
    config = load_budgets(EXAMPLE)
    assert config.teams["support"] == Limit(soft_usd=Decimal(400), hard_usd=Decimal(500))
    assert config.teams["marketing"].hard_usd is None
    assert config.products["help-centre"].soft_usd is None


def test_decimal_amounts_load_exactly(tmp_path: Path) -> None:
    path = tmp_path / "budgets.yaml"
    path.write_text("teams:\n  support:\n    hard_usd: 0.1\n", encoding="utf-8")
    assert load_budgets(path).teams["support"].hard_usd == Decimal("0.1")


def test_empty_file_means_no_budgets(tmp_path: Path) -> None:
    path = tmp_path / "budgets.yaml"
    path.write_text("", encoding="utf-8")
    assert load_budgets(path) == BudgetConfig()


@pytest.mark.parametrize(
    "text",
    [
        "teams:\n  support:\n    soft_usd: 60\n    hard_usd: 50\n",
        "teams:\n  support:\n    limit_usd: 50\n",
        "departments:\n  support:\n    hard_usd: 50\n",
        "teams: [support\n",
    ],
    ids=["soft-above-hard", "unknown-limit-key", "unknown-section", "bad-yaml"],
)
def test_invalid_files_are_rejected_with_the_path(tmp_path: Path, text: str) -> None:
    path = tmp_path / "budgets.yaml"
    path.write_text(text, encoding="utf-8")
    with pytest.raises(BudgetConfigError, match=r"budgets\.yaml"):
        load_budgets(path)


def test_missing_file_is_a_config_error(tmp_path: Path) -> None:
    with pytest.raises(BudgetConfigError, match="Cannot read"):
        load_budgets(tmp_path / "nope.yaml")


def test_month_boundaries() -> None:
    assert month_start(NOW) == datetime(2026, 12, 1, tzinfo=UTC)
    assert next_month_start(NOW) == datetime(2027, 1, 1, tzinfo=UTC)
    assert next_month_start(datetime(2026, 11, 30, 23, 59, tzinfo=UTC)) == datetime(
        2026, 12, 1, tzinfo=UTC
    )


def test_month_is_taken_in_utc() -> None:
    # 1 Jan 03:00 in UTC+05:30 is still 31 Dec in UTC.
    local = datetime(2027, 1, 1, 3, 0, tzinfo=timezone(timedelta(hours=5, minutes=30)))
    assert month_start(local) == datetime(2026, 12, 1, tzinfo=UTC)


def test_status_thresholds_are_inclusive() -> None:
    limit = Limit(soft_usd=Decimal(40), hard_usd=Decimal(50))
    below = BudgetStatus("team", "support", limit, Decimal("39.99"))
    assert not below.soft_reached
    assert below.plus(Decimal("0.01")).soft_reached
    assert not below.plus(Decimal("0.01")).hard_reached
    assert BudgetStatus("team", "support", limit, Decimal(50)).hard_reached


def test_status_describes_itself_in_plain_english() -> None:
    status = BudgetStatus("team", "support", Limit(soft_usd=Decimal(40)), Decimal("41.234"))
    assert status.describe() == "team 'support' has spent $41.23 this month (soft limit $40.00)"


def test_sub_cent_amounts_are_shown_in_full() -> None:
    status = BudgetStatus("team", "support", Limit(hard_usd=Decimal("0.00006")), Decimal("3.5E-5"))
    assert status.describe() == (
        "team 'support' has spent $0.000035 this month (hard limit $0.00006)"
    )


def test_large_amounts_get_thousands_separators() -> None:
    status = BudgetStatus("team", "support", Limit(hard_usd=Decimal(1500)), Decimal("1234.5"))
    assert status.describe() == (
        "team 'support' has spent $1,234.50 this month (hard limit $1,500.00)"
    )


def test_statuses_count_only_this_month_and_the_right_scope(tmp_path: Path) -> None:
    log = CallLog(tmp_path / "calls.db")
    log.append(record(SUPPORT, "10"))
    log.append(record(Attribution("support", "returns-bot", "refunds"), "5"))
    log.append(record(Attribution("marketing", "help-centre", "faq-drafts"), "2"))
    log.append(record(SUPPORT, "100", at=datetime(2026, 11, 30, 23, 59, tzinfo=UTC)))
    config = BudgetConfig(
        teams={"support": Limit(hard_usd=Decimal(50))},
        products={"help-centre": Limit(soft_usd=Decimal(8))},
    )

    team, product = Budgets(config, log).statuses(SUPPORT, NOW)

    assert (team.scope, team.name, team.spent_usd) == ("team", "support", Decimal(15))
    assert (product.scope, product.name, product.spent_usd) == (
        "product",
        "help-centre",
        Decimal(12),
    )


def test_no_statuses_without_a_matching_budget(tmp_path: Path) -> None:
    config = BudgetConfig(teams={"marketing": Limit(hard_usd=Decimal(1))})
    assert Budgets(config, CallLog(tmp_path / "calls.db")).statuses(SUPPORT, NOW) == []
