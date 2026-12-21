"""Monthly budgets per team and per product, read from a YAML file.

Each budget has a soft limit, a hard limit, or both, in US dollars per calendar
month (UTC)::

    teams:
      support:
        soft_usd: 40
        hard_usd: 50
    products:
      help-centre:
        hard_usd: 30

Spend is read from the call log. A soft limit only warns: the call goes ahead and
the response carries an ``X-Budget-Warning`` header. A hard limit blocks: once a
team or product has spent its hard limit this month, further calls are refused
with a 429 until the month rolls over. The check runs before the call, so the
call that crosses the hard limit still completes; a budget can be overshot by at
most one call.

Teams and products with no entry have no budget.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from typing import Literal, Self

import yaml
from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator

from llm_gateway_controls.attribution import Attribution
from llm_gateway_controls.call_log import CallLog

Scope = Literal["team", "product"]


class BudgetConfigError(ValueError):
    """Raised when a budget file cannot be read or does not validate."""


class Limit(BaseModel):
    """A soft limit, a hard limit, or both, in US dollars per month."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    soft_usd: Decimal | None = Field(default=None, gt=0)
    hard_usd: Decimal | None = Field(default=None, gt=0)

    @model_validator(mode="after")
    def _check(self) -> Self:
        if self.soft_usd is None and self.hard_usd is None:
            raise ValueError("a budget needs soft_usd, hard_usd or both")
        if (
            self.soft_usd is not None
            and self.hard_usd is not None
            and self.soft_usd > self.hard_usd
        ):
            raise ValueError("soft_usd must not be above hard_usd")
        return self


class BudgetConfig(BaseModel):
    """Every budget the gateway enforces."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    teams: dict[str, Limit] = Field(default_factory=dict)
    products: dict[str, Limit] = Field(default_factory=dict)


def load_budgets(path: str | Path) -> BudgetConfig:
    """Read and validate a budget file. An empty file means no budgets."""
    try:
        raw = yaml.safe_load(Path(path).read_text(encoding="utf-8"))
    except (OSError, yaml.YAMLError) as error:
        raise BudgetConfigError(f"Cannot read budget file {path}: {error}") from error
    try:
        return BudgetConfig.model_validate(raw or {})
    except ValidationError as error:
        raise BudgetConfigError(f"Invalid budget file {path}:\n{error}") from error


def month_start(moment: datetime) -> datetime:
    """Midnight UTC on the first day of ``moment``'s month (in UTC)."""
    utc = moment.astimezone(UTC)
    return utc.replace(day=1, hour=0, minute=0, second=0, microsecond=0)


def next_month_start(moment: datetime) -> datetime:
    """Midnight UTC on the first day of the month after ``moment``'s."""
    start = month_start(moment)
    if start.month == 12:
        return start.replace(year=start.year + 1, month=1)
    return start.replace(month=start.month + 1)


def _usd(amount: Decimal) -> str:
    """Dollars to the cent, or in full below a cent so a tiny budget never reads as $0.00."""
    if 0 < amount < Decimal("0.01"):
        return f"${amount.normalize():f}"
    return f"${amount:,.2f}"


@dataclass(frozen=True, slots=True)
class BudgetStatus:
    """How much of one budget has been spent this month."""

    scope: Scope
    name: str
    limit: Limit
    spent_usd: Decimal

    @property
    def hard_reached(self) -> bool:
        return self.limit.hard_usd is not None and self.spent_usd >= self.limit.hard_usd

    @property
    def soft_reached(self) -> bool:
        return self.limit.soft_usd is not None and self.spent_usd >= self.limit.soft_usd

    def plus(self, cost_usd: Decimal) -> BudgetStatus:
        """The same budget after one more call costing ``cost_usd``."""
        return BudgetStatus(self.scope, self.name, self.limit, self.spent_usd + cost_usd)

    def describe(self) -> str:
        """One plain-English line, e.g. for a header or an error message."""
        limits = [
            f"{kind} limit {_usd(value)}"
            for kind, value in (("soft", self.limit.soft_usd), ("hard", self.limit.hard_usd))
            if value is not None
        ]
        return (
            f"{self.scope} '{self.name}' has spent {_usd(self.spent_usd)} this month "
            f"({', '.join(limits)})"
        )


class Budgets:
    """Checks calls against a :class:`BudgetConfig` using spend from a :class:`CallLog`."""

    def __init__(self, config: BudgetConfig, call_log: CallLog) -> None:
        self.config = config
        self.call_log = call_log

    def statuses(self, attribution: Attribution, now: datetime) -> list[BudgetStatus]:
        """This month's spend against every budget that applies to the call, team first."""
        since = month_start(now)
        statuses: list[BudgetStatus] = []
        team_limit = self.config.teams.get(attribution.team)
        if team_limit is not None:
            spent = self.call_log.spend(since=since, team=attribution.team)
            statuses.append(BudgetStatus("team", attribution.team, team_limit, spent))
        product_limit = self.config.products.get(attribution.product)
        if product_limit is not None:
            spent = self.call_log.spend(since=since, product=attribution.product)
            statuses.append(BudgetStatus("product", attribution.product, product_limit, spent))
        return statuses
