"""The ``gateway`` command line.

    gateway chargeback --month 2026-12              # table for the terminal
    gateway chargeback --month 2026-12 --format csv # for a spreadsheet

The call log is read from ``--db``, or ``GATEWAY_DB``, or ``gateway.db``, the
same place the gateway writes it. Without ``--month`` the current month (UTC)
is reported.
"""

from __future__ import annotations

import argparse
import os
import sys
from collections.abc import Callable, Sequence
from datetime import UTC, datetime

from llm_gateway_controls import __version__
from llm_gateway_controls.chargeback import Month, chargeback

DEFAULT_DB_PATH = "gateway.db"


def _month(text: str) -> Month:
    try:
        return Month.parse(text)
    except ValueError as error:
        raise argparse.ArgumentTypeError(str(error)) from error


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="gateway", description="Controls for the LLM gateway's call log."
    )
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    commands = parser.add_subparsers(dest="command", required=True)

    report = commands.add_parser(
        "chargeback", help="Spend for one month by team and product, from the call log."
    )
    report.add_argument(
        "--month", type=_month, help="Month to report, as YYYY-MM (UTC). Default: this month."
    )
    report.add_argument(
        "--db",
        default=None,
        help=f"Path to the call log. Default: $GATEWAY_DB or {DEFAULT_DB_PATH}.",
    )
    report.add_argument(
        "--format", choices=("table", "csv"), default="table", help="Output format."
    )
    return parser


def main(
    argv: Sequence[str] | None = None,
    *,
    clock: Callable[[], datetime] = lambda: datetime.now(UTC),
) -> int:
    """Run the command line and return the exit status."""
    args = build_parser().parse_args(argv)
    if args.command == "chargeback":
        month: Month = args.month or Month.containing(clock())
        db_path: str = args.db or os.environ.get("GATEWAY_DB", DEFAULT_DB_PATH)
        report = chargeback(db_path, month)
        output = report.to_csv() if args.format == "csv" else report.to_table() + "\n"
        sys.stdout.write(output)
        return 0
    raise AssertionError(f"unhandled command {args.command!r}")  # argparse requires one


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
