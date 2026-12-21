"""The gateway: a FastAPI app with one chat route that forwards to a provider.

Every call must say who it is for (``X-Team``, ``X-Product``, ``X-Use-Case``)
and every forwarded call is written to the call log. Run it locally with::

    uv run uvicorn llm_gateway_controls.app:app --reload

The log goes to ``gateway.db`` in the working directory unless ``GATEWAY_DB``
points somewhere else. Budgets are read from the YAML file named by
``GATEWAY_BUDGETS``; without it no budgets are enforced.
"""

from __future__ import annotations

import math
import os
import time
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Annotated

from fastapi import Depends, FastAPI, HTTPException, Request, Response, status

from llm_gateway_controls import __version__
from llm_gateway_controls.attribution import (
    Attribution,
    MissingAttributionError,
    attribution_from_headers,
)
from llm_gateway_controls.budgets import BudgetConfig, Budgets, load_budgets, next_month_start
from llm_gateway_controls.call_log import CallLog, CallRecord
from llm_gateway_controls.providers import MockProvider, Provider, UnknownModelError
from llm_gateway_controls.schemas import ChatRequest, ChatResponse, Message, Usage

# Costs are computed exactly with Decimal and rounded only when reported.
COST_DECIMAL_PLACES = 8
CALL_ID_HEADER = "X-Call-Id"
BUDGET_WARNING_HEADER = "X-Budget-Warning"
DEFAULT_DB_PATH = "gateway.db"


def _utc_now() -> datetime:
    return datetime.now(UTC)


def require_attribution(request: Request) -> Attribution:
    """FastAPI dependency: refuse the call before any tokens are spent if it is unattributed."""
    try:
        return attribution_from_headers(request.headers)
    except MissingAttributionError as error:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, detail=str(error)) from error


def create_app(
    provider: Provider | None = None,
    call_log: CallLog | None = None,
    budgets: BudgetConfig | None = None,
    *,
    timer: Callable[[], float] = time.perf_counter,
    clock: Callable[[], datetime] = _utc_now,
) -> FastAPI:
    """Build a gateway that forwards chat calls to ``provider`` and logs them to ``call_log``.

    ``budgets`` sets the monthly soft and hard limits; when it is ``None`` they are
    loaded from the file in ``GATEWAY_BUDGETS``, if that is set.

    ``timer`` (seconds, monotonic) measures latency and ``clock`` stamps each row;
    both can be replaced in tests.
    """
    backend: Provider = provider if provider is not None else MockProvider()
    log = (
        call_log if call_log is not None else CallLog(os.environ.get("GATEWAY_DB", DEFAULT_DB_PATH))
    )
    if budgets is None:
        budgets_path = os.environ.get("GATEWAY_BUDGETS")
        budgets = load_budgets(budgets_path) if budgets_path else BudgetConfig()
    guard = Budgets(budgets, log)
    gateway = FastAPI(title="llm-gateway-controls", version=__version__)

    @gateway.post("/v1/chat", response_model=ChatResponse)
    def chat(
        request: ChatRequest,
        response: Response,
        attribution: Annotated[Attribution, Depends(require_attribution)],
    ) -> ChatResponse:
        now = clock()
        statuses = guard.statuses(attribution, now)
        exhausted = [budget for budget in statuses if budget.hard_reached]
        if exhausted:
            resets = next_month_start(now)
            raise HTTPException(
                status.HTTP_429_TOO_MANY_REQUESTS,
                detail=(
                    "Monthly budget exhausted: "
                    + "; ".join(budget.describe() for budget in exhausted)
                    + f". Calls resume on {resets:%Y-%m-%d} (UTC), or ask the budget owner "
                    "to raise the hard limit."
                ),
                headers={"Retry-After": str(math.ceil((resets - now).total_seconds()))},
            )

        started = timer()
        try:
            completion = backend.complete(request.model, request.messages)
        except UnknownModelError as error:
            raise HTTPException(status.HTTP_400_BAD_REQUEST, detail=str(error)) from error
        latency_ms = (timer() - started) * 1000

        call_id = log.append(
            CallRecord(
                created_at=now,
                attribution=attribution,
                requested_model=request.model,
                route=completion.tier.name,
                prompt_tokens=completion.prompt_tokens,
                completion_tokens=completion.completion_tokens,
                latency_ms=latency_ms,
                cost_usd=completion.cost_usd,
                cache_hit=False,
            )
        )
        response.headers[CALL_ID_HEADER] = str(call_id)
        warnings = [
            budget.describe()
            for budget in (before.plus(completion.cost_usd) for before in statuses)
            if budget.soft_reached
        ]
        if warnings:
            response.headers[BUDGET_WARNING_HEADER] = "; ".join(warnings)

        return ChatResponse(
            model=completion.tier.name,
            message=Message(role="assistant", content=completion.content),
            usage=Usage(
                prompt_tokens=completion.prompt_tokens,
                completion_tokens=completion.completion_tokens,
                total_tokens=completion.prompt_tokens + completion.completion_tokens,
                cost_usd=float(round(completion.cost_usd, COST_DECIMAL_PLACES)),
            ),
        )

    return gateway


app = create_app()
