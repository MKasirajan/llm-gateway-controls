"""Monthly chargeback: what each team and product spent, read from the call log.

The report groups one calendar month (UTC) of logged calls by team and product
and gives, for each group, the number of calls, how many were served from
cache, the tokens and the exact cost. Each team gets a subtotal and the report
ends with a grand total, so the numbers can be sent to finance as they are.
"""

from __future__ import annotations

import csv
import io
import re
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path

from llm_gateway_controls.budgets import next_month_start
from llm_gateway_controls.call_log import CallLog, CallRecord

_MONTH = re.compile(r"(?P<year>\d{4})-(?P<month>\d{2})")
# Costs are exact in the log; the report rounds to a hundredth of a cent.
REPORT_DECIMAL_PLACES = 4


@dataclass(frozen=True, slots=True)
class Month:
    """One calendar month in UTC, written ``YYYY-MM``."""

    year: int
    month: int

    def __post_init__(self) -> None:
        if not 1 <= self.month <= 12:
            raise ValueError(f"Month must be between 01 and 12, got {self.month:02d}.")

    @classmethod
    def parse(cls, text: str) -> Month:
        match = _MONTH.fullmatch(text.strip())
        if match is None:
            raise ValueError(f"Month must look like 2026-12, got {text!r}.")
        return cls(int(match["year"]), int(match["month"]))

    @classmethod
    def containing(cls, moment: datetime) -> Month:
        utc = moment.astimezone(UTC)
        return cls(utc.year, utc.month)

    @property
    def start(self) -> datetime:
        return datetime(self.year, self.month, 1, tzinfo=UTC)

    @property
    def end(self) -> datetime:
        """The first instant of the following month (exclusive)."""
        return next_month_start(self.start)

    def __contains__(self, moment: object) -> bool:
        return isinstance(moment, datetime) and self.start <= moment < self.end

    def __str__(self) -> str:
        return f"{self.year:04d}-{self.month:02d}"


@dataclass(slots=True)
class LineItem:
    """Totals for one group of calls (a team and product, a team, or everything)."""

    team: str
    product: str
    calls: int = 0
    cache_hits: int = 0
    prompt_tokens: int = 0
    completion_tokens: int = 0
    cost_usd: Decimal = field(default_factory=lambda: Decimal(0))

    @property
    def total_tokens(self) -> int:
        return self.prompt_tokens + self.completion_tokens

    def add(self, record: CallRecord) -> None:
        self.calls += 1
        self.cache_hits += int(record.cache_hit)
        self.prompt_tokens += record.prompt_tokens
        self.completion_tokens += record.completion_tokens
        self.cost_usd += record.cost_usd


@dataclass(frozen=True, slots=True)
class ChargebackReport:
    """Spend for one month, by team and product, with team subtotals and a grand total."""

    month: Month
    lines: tuple[LineItem, ...]
    team_totals: tuple[LineItem, ...]
    total: LineItem

    def to_table(self) -> str:
        """A plain-text table for a terminal or an email."""
        headers = ("team", "product", "calls", "cache hits", "tokens", "cost (USD)")
        rows: list[tuple[str, ...]] = []
        for team_total in self.team_totals:
            for line in self.lines:
                if line.team == team_total.team:
                    rows.append(_cells(line))
            rows.append(_cells(team_total))
        rows.append(_cells(self.total))
        widths = [max(len(row[i]) for row in (headers, *rows)) for i in range(len(headers))]

        def render(row: tuple[str, ...]) -> str:
            cells = [
                cell.ljust(width) if i < 2 else cell.rjust(width)
                for i, (cell, width) in enumerate(zip(row, widths, strict=True))
            ]
            return "  ".join(cells).rstrip()

        rule = "  ".join("-" * width for width in widths)
        out = [f"Chargeback for {self.month} (UTC)", "", render(headers), rule]
        for row in rows:
            if row[0] == "TOTAL":
                out.append(rule)
            out.append(render(row))
        if not self.lines:
            out.insert(2, "No calls were logged this month.")
            out.insert(3, "")
        return "\n".join(out)

    def to_csv(self) -> str:
        """One row per team and product, with exact costs, for a spreadsheet."""
        buffer = io.StringIO()
        writer = csv.writer(buffer, lineterminator="\n")
        writer.writerow(
            [
                "month",
                "team",
                "product",
                "calls",
                "cache_hits",
                "prompt_tokens",
                "completion_tokens",
                "cost_usd",
            ]
        )
        for line in self.lines:
            writer.writerow(
                [
                    str(self.month),
                    line.team,
                    line.product,
                    line.calls,
                    line.cache_hits,
                    line.prompt_tokens,
                    line.completion_tokens,
                    str(line.cost_usd),
                ]
            )
        return buffer.getvalue()


def _cells(line: LineItem) -> tuple[str, ...]:
    cost = line.cost_usd.quantize(Decimal(1).scaleb(-REPORT_DECIMAL_PLACES))
    return (
        line.team,
        line.product,
        f"{line.calls:,}",
        f"{line.cache_hits:,}",
        f"{line.total_tokens:,}",
        f"{cost:,}",
    )


def build_report(records: Iterable[CallRecord], month: Month) -> ChargebackReport:
    """Group the calls made in ``month`` by team and product."""
    by_group: dict[tuple[str, str], LineItem] = {}
    by_team: dict[str, LineItem] = {}
    total = LineItem(team="TOTAL", product="")
    for record in records:
        if record.created_at not in month:
            continue
        team, product = record.attribution.team, record.attribution.product
        by_group.setdefault((team, product), LineItem(team, product)).add(record)
        by_team.setdefault(team, LineItem(team, "(team total)")).add(record)
        total.add(record)
    return ChargebackReport(
        month=month,
        lines=tuple(by_group[key] for key in sorted(by_group)),
        team_totals=tuple(by_team[team] for team in sorted(by_team)),
        total=total,
    )


def chargeback(db_path: str | Path, month: Month) -> ChargebackReport:
    """Build the report for ``month`` from the call log at ``db_path``.

    A log that does not exist yet means nothing was spent; no file is created.
    """
    path = Path(db_path)
    records = CallLog(path).records() if path.exists() else []
    return build_report(records, month)
