"""The gateway: a FastAPI app with one chat route that forwards to a provider.

Every call must say who it is for (``X-Team``, ``X-Product``, ``X-Use-Case``)
and every forwarded call is written to the call log. Run it locally with::

    uv run uvicorn llm_gateway_controls.app:app --reload

The log goes to ``gateway.db`` in the working directory unless ``GATEWAY_DB``
points somewhere else. Budgets are read from the YAML file named by
``GATEWAY_BUDGETS``; without it no budgets are enforced. Routing rules are read
from the YAML file named by ``GATEWAY_ROUTING``; without it every call goes to the
tier it asked for. ``GATEWAY_CACHE_TTL_SECONDS`` turns on the prompt cache; without
it nothing is cached. Each call is traced as one OpenTelemetry span, printed to the
console unless ``GATEWAY_TRACES`` says ``otlp`` or ``off``.
"""

from __future__ import annotations

import math
import os
import time
from collections.abc import Callable
from datetime import UTC, datetime
from decimal import Decimal
from typing import Annotated

from fastapi import Depends, FastAPI, HTTPException, Request, Response, status
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.trace import Span, SpanKind, Status, StatusCode

from llm_gateway_controls import __version__, tracing
from llm_gateway_controls.attribution import (
    Attribution,
    MissingAttributionError,
    attribution_from_headers,
)
from llm_gateway_controls.budgets import BudgetConfig, Budgets, load_budgets, next_month_start
from llm_gateway_controls.cache import CachedReply, PromptCache, cache_key
from llm_gateway_controls.call_log import CallLog, CallRecord
from llm_gateway_controls.providers import Completion, MockProvider, Provider, UnknownModelError
from llm_gateway_controls.routing import NoRouteError, Router, RoutingConfig, load_routing
from llm_gateway_controls.schemas import ChatRequest, ChatResponse, Message, Usage

# Costs are computed exactly with Decimal and rounded only when reported.
COST_DECIMAL_PLACES = 8
CALL_ID_HEADER = "X-Call-Id"
BUDGET_WARNING_HEADER = "X-Budget-Warning"
ROUTE_HEADER = "X-Route"
ROUTE_REASON_HEADER = "X-Route-Reason"
CACHE_HEADER = "X-Cache"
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
    routing: RoutingConfig | None = None,
    cache: PromptCache | None = None,
    tracer_provider: TracerProvider | None = None,
    *,
    timer: Callable[[], float] = time.perf_counter,
    clock: Callable[[], datetime] = _utc_now,
) -> FastAPI:
    """Build a gateway that forwards chat calls to ``provider`` and logs them to ``call_log``.

    ``budgets`` sets the monthly soft and hard limits; when it is ``None`` they are
    loaded from the file in ``GATEWAY_BUDGETS``, if that is set. ``routing`` and
    ``cache`` work the same way with ``GATEWAY_ROUTING`` and
    ``GATEWAY_CACHE_TTL_SECONDS``, and ``tracer_provider`` with ``GATEWAY_TRACES``.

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
    if routing is None:
        routing_path = os.environ.get("GATEWAY_ROUTING")
        routing = load_routing(routing_path) if routing_path else RoutingConfig()
    router = Router(routing, backend.tiers)
    if cache is None:
        ttl = os.environ.get("GATEWAY_CACHE_TTL_SECONDS")
        cache = PromptCache(float(ttl)) if ttl else None
    if tracer_provider is None:
        tracer_provider = tracing.tracer_provider_from_env()
    tracer = tracer_provider.get_tracer(__name__, __version__)
    gateway = FastAPI(title="llm-gateway-controls", version=__version__)

    @gateway.post("/v1/chat", response_model=ChatResponse)
    def chat(
        request: ChatRequest,
        response: Response,
        attribution: Annotated[Attribution, Depends(require_attribution)],
    ) -> ChatResponse:
        # A refused or blocked call is an expected outcome, not a crash: the span records
        # the status code and reason instead of an exception stack.
        with tracer.start_as_current_span(
            tracing.SPAN_NAME,
            kind=SpanKind.SERVER,
            attributes={
                tracing.OPERATION: "chat",
                tracing.REQUEST_MODEL: request.model,
                tracing.TEAM: attribution.team,
                tracing.PRODUCT: attribution.product,
                tracing.USE_CASE: attribution.use_case,
            },
            record_exception=False,
            set_status_on_exception=False,
        ) as span:
            try:
                reply = serve(request, response, attribution, span)
            except HTTPException as error:
                span.set_attribute(tracing.HTTP_STATUS, error.status_code)
                span.set_status(Status(StatusCode.ERROR, str(error.detail)))
                raise
            span.set_attribute(tracing.HTTP_STATUS, status.HTTP_200_OK)
            return reply

    def serve(
        request: ChatRequest, response: Response, attribution: Attribution, span: Span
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

        try:
            route = router.route(request.model, attribution.use_case, request.messages)
        except NoRouteError as error:
            raise HTTPException(status.HTTP_400_BAD_REQUEST, detail=str(error)) from error

        started = timer()
        key = cache_key(attribution.team, route.tier, request.messages)
        cached = cache.get(key) if cache is not None else None
        if cached is not None:
            completion = Completion(
                tier=backend.tiers[route.tier],
                content=cached.content,
                prompt_tokens=cached.prompt_tokens,
                completion_tokens=cached.completion_tokens,
            )
        else:
            try:
                completion = backend.complete(route.tier, request.messages)
            except UnknownModelError as error:
                raise HTTPException(status.HTTP_400_BAD_REQUEST, detail=str(error)) from error
            if cache is not None:
                cache.put(
                    key,
                    CachedReply(
                        content=completion.content,
                        prompt_tokens=completion.prompt_tokens,
                        completion_tokens=completion.completion_tokens,
                    ),
                )
        latency_ms = (timer() - started) * 1000
        # A cache hit never reaches the provider, so it costs nothing.
        cost_usd = Decimal(0) if cached is not None else completion.cost_usd

        call_id = log.append(
            CallRecord(
                created_at=now,
                attribution=attribution,
                requested_model=request.model,
                route=completion.tier.name,
                prompt_tokens=completion.prompt_tokens,
                completion_tokens=completion.completion_tokens,
                latency_ms=latency_ms,
                cost_usd=cost_usd,
                cache_hit=cached is not None,
            )
        )
        response.headers[CALL_ID_HEADER] = str(call_id)
        response.headers[ROUTE_HEADER] = route.tier
        response.headers[ROUTE_REASON_HEADER] = route.reason
        if cache is not None:
            response.headers[CACHE_HEADER] = "hit" if cached is not None else "miss"
        warnings = [
            budget.describe()
            for budget in (before.plus(cost_usd) for before in statuses)
            if budget.soft_reached
        ]
        if warnings:
            response.headers[BUDGET_WARNING_HEADER] = "; ".join(warnings)

        span.set_attributes(
            {
                tracing.RESPONSE_MODEL: completion.tier.name,
                tracing.INPUT_TOKENS: completion.prompt_tokens,
                tracing.OUTPUT_TOKENS: completion.completion_tokens,
                tracing.ROUTE_REASON: route.reason,
                tracing.CACHE_HIT: cached is not None,
                tracing.COST_USD: float(cost_usd),
                tracing.CALL_ID: call_id,
                tracing.BUDGET_WARNING: bool(warnings),
            }
        )

        return ChatResponse(
            model=completion.tier.name,
            message=Message(role="assistant", content=completion.content),
            usage=Usage(
                prompt_tokens=completion.prompt_tokens,
                completion_tokens=completion.completion_tokens,
                total_tokens=completion.prompt_tokens + completion.completion_tokens,
                cost_usd=float(round(cost_usd, COST_DECIMAL_PLACES)),
            ),
        )

    return gateway


app = create_app()
