"""A SQLite log of every call the gateway forwards.

One row per call: who it is charged to, which model answered, the tokens, the
latency, the cost and whether it was served from cache. Budgets and chargeback
are later read from this table.

Costs are stored as decimal strings so the sum of a month's calls is exact.
Each operation opens its own connection, so the log is safe to use from the
worker threads FastAPI runs sync routes on, and nothing touches the disk until
the first call is logged.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from contextlib import closing, contextmanager
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from pathlib import Path

from llm_gateway_controls.attribution import Attribution

_SCHEMA = """
CREATE TABLE IF NOT EXISTS calls (
    id                INTEGER PRIMARY KEY AUTOINCREMENT,
    created_at        TEXT    NOT NULL,
    team              TEXT    NOT NULL,
    product           TEXT    NOT NULL,
    use_case          TEXT    NOT NULL,
    requested_model   TEXT    NOT NULL,
    route             TEXT    NOT NULL,
    prompt_tokens     INTEGER NOT NULL CHECK (prompt_tokens >= 0),
    completion_tokens INTEGER NOT NULL CHECK (completion_tokens >= 0),
    latency_ms        REAL    NOT NULL CHECK (latency_ms >= 0),
    cost_usd          TEXT    NOT NULL,
    cache_hit         INTEGER NOT NULL CHECK (cache_hit IN (0, 1))
)
"""

_COLUMNS = (
    "created_at, team, product, use_case, requested_model, route, "
    "prompt_tokens, completion_tokens, latency_ms, cost_usd, cache_hit"
)


@dataclass(frozen=True, slots=True)
class CallRecord:
    """One logged call.

    ``requested_model`` is what the caller asked for (a tier name or ``"auto"``);
    ``route`` is the model tier the router chose. On a cache hit ``cost_usd`` is
    zero and the token counts describe the cached reply that was served.
    """

    created_at: datetime
    attribution: Attribution
    requested_model: str
    route: str
    prompt_tokens: int
    completion_tokens: int
    latency_ms: float
    cost_usd: Decimal
    cache_hit: bool = False

    @property
    def total_tokens(self) -> int:
        return self.prompt_tokens + self.completion_tokens


class CallLog:
    """Append-only call log in a SQLite file."""

    def __init__(self, path: str | Path) -> None:
        self.path = Path(path)

    @contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        # closing() closes the file; the inner ``connection`` commits on success or rolls back.
        with closing(sqlite3.connect(self.path)) as connection, connection:
            connection.execute(_SCHEMA)
            yield connection

    def append(self, record: CallRecord) -> int:
        """Write one call and return its row id."""
        if record.created_at.tzinfo is None:
            raise ValueError("CallRecord.created_at must be timezone-aware.")
        with self._connect() as connection:
            cursor = connection.execute(
                f"INSERT INTO calls ({_COLUMNS}) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    record.created_at.isoformat(),
                    record.attribution.team,
                    record.attribution.product,
                    record.attribution.use_case,
                    record.requested_model,
                    record.route,
                    record.prompt_tokens,
                    record.completion_tokens,
                    record.latency_ms,
                    str(record.cost_usd),
                    int(record.cache_hit),
                ),
            )
            row_id = cursor.lastrowid
        assert row_id is not None  # always set after a successful INSERT
        return row_id

    def records(self) -> list[CallRecord]:
        """Every logged call, oldest first."""
        with self._connect() as connection:
            rows = connection.execute(f"SELECT {_COLUMNS} FROM calls ORDER BY id").fetchall()
        return [_to_record(row) for row in rows]

    def spend(
        self,
        *,
        since: datetime,
        team: str | None = None,
        product: str | None = None,
    ) -> Decimal:
        """Exact total cost of calls made at or after ``since``, optionally for one team/product.

        Before anything has been logged the spend is zero and no file is created.
        """
        if since.tzinfo is None:
            raise ValueError("since must be timezone-aware.")
        if not self.path.exists():
            return Decimal(0)
        conditions: list[str] = []
        params: list[str] = []
        if team is not None:
            conditions.append("team = ?")
            params.append(team)
        if product is not None:
            conditions.append("product = ?")
            params.append(product)
        where = f" WHERE {' AND '.join(conditions)}" if conditions else ""
        with self._connect() as connection:
            rows = connection.execute(
                f"SELECT created_at, cost_usd FROM calls{where}", params
            ).fetchall()
        # Timestamps are compared as datetimes, not strings, so mixed UTC offsets are safe.
        return sum(
            (
                Decimal(str(cost))
                for created_at, cost in rows
                if datetime.fromisoformat(str(created_at)) >= since
            ),
            Decimal(0),
        )


def _to_record(row: tuple[object, ...]) -> CallRecord:
    (
        created_at,
        team,
        product,
        use_case,
        requested_model,
        route,
        prompt_tokens,
        completion_tokens,
        latency_ms,
        cost_usd,
        cache_hit,
    ) = row
    return CallRecord(
        created_at=datetime.fromisoformat(str(created_at)),
        attribution=Attribution(team=str(team), product=str(product), use_case=str(use_case)),
        requested_model=str(requested_model),
        route=str(route),
        prompt_tokens=int(str(prompt_tokens)),
        completion_tokens=int(str(completion_tokens)),
        latency_ms=float(str(latency_ms)),
        cost_usd=Decimal(str(cost_usd)),
        cache_hit=bool(cache_hit),
    )
