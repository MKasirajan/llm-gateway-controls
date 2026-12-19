"""Who is spending: the attribution every call must carry.

A call without a team, a product and a use case cannot be charged back to
anyone, so the gateway refuses it before any tokens are spent.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Final

TEAM_HEADER: Final = "X-Team"
PRODUCT_HEADER: Final = "X-Product"
USE_CASE_HEADER: Final = "X-Use-Case"
REQUIRED_HEADERS: Final = (TEAM_HEADER, PRODUCT_HEADER, USE_CASE_HEADER)


@dataclass(frozen=True, slots=True)
class Attribution:
    """The team, product and use case a call is charged to."""

    team: str
    product: str
    use_case: str


class MissingAttributionError(ValueError):
    """Raised when a call does not say who it should be charged to."""

    def __init__(self, missing: tuple[str, ...]) -> None:
        self.missing = missing
        super().__init__(
            f"Missing attribution header(s): {', '.join(missing)}. "
            f"Every call must send {', '.join(REQUIRED_HEADERS)} "
            "so its cost can be charged back."
        )


def attribution_from_headers(headers: Mapping[str, str]) -> Attribution:
    """Read the attribution headers, treating blank values as missing.

    ``headers`` should match names case-insensitively, as HTTP headers do
    (Starlette's ``Headers`` does).
    """
    values = {name: (headers.get(name) or "").strip() for name in REQUIRED_HEADERS}
    missing = tuple(name for name, value in values.items() if not value)
    if missing:
        raise MissingAttributionError(missing)
    return Attribution(
        team=values[TEAM_HEADER],
        product=values[PRODUCT_HEADER],
        use_case=values[USE_CASE_HEADER],
    )
