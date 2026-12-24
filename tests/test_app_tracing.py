"""Every gateway call becomes one span that says who, which model, what it cost and why."""

from collections.abc import Iterator
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from opentelemetry.sdk.trace import ReadableSpan, TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
from opentelemetry.trace import SpanKind, StatusCode

from llm_gateway_controls.app import create_app
from llm_gateway_controls.budgets import BudgetConfig, Limit
from llm_gateway_controls.cache import PromptCache
from llm_gateway_controls.call_log import CallLog

HEADERS = {"X-Team": "support", "X-Product": "help-centre", "X-Use-Case": "parcel-tracking"}
BODY: dict[str, Any] = {
    "model": "economy",
    "messages": [{"role": "user", "content": "Where is my parcel?"}],
}


@pytest.fixture
def exporter() -> Iterator[InMemorySpanExporter]:
    memory = InMemorySpanExporter()
    yield memory
    memory.clear()


@pytest.fixture
def provider(exporter: InMemorySpanExporter) -> TracerProvider:
    tracer_provider = TracerProvider()
    tracer_provider.add_span_processor(SimpleSpanProcessor(exporter))
    return tracer_provider


def client(tmp_path: Path, provider: TracerProvider, **kwargs: Any) -> TestClient:
    gateway = create_app(
        call_log=CallLog(tmp_path / "calls.db"), tracer_provider=provider, **kwargs
    )
    return TestClient(gateway, headers=HEADERS)


def only_span(exporter: InMemorySpanExporter) -> ReadableSpan:
    (span,) = exporter.get_finished_spans()
    return span


def test_a_call_becomes_one_span_with_attribution_tokens_and_cost(
    tmp_path: Path, provider: TracerProvider, exporter: InMemorySpanExporter
) -> None:
    response = client(tmp_path, provider).post("/v1/chat", json=BODY)
    span = only_span(exporter)
    attributes = dict(span.attributes or {})
    usage = response.json()["usage"]

    assert span.name == "gateway.chat"
    assert span.kind is SpanKind.SERVER
    assert span.status.status_code is StatusCode.UNSET
    assert attributes["gen_ai.operation.name"] == "chat"
    assert attributes["gen_ai.request.model"] == "economy"
    assert attributes["gen_ai.response.model"] == "economy"
    assert attributes["gen_ai.usage.input_tokens"] == usage["prompt_tokens"]
    assert attributes["gen_ai.usage.output_tokens"] == usage["completion_tokens"]
    assert attributes["gateway.team"] == "support"
    assert attributes["gateway.product"] == "help-centre"
    assert attributes["gateway.use_case"] == "parcel-tracking"
    assert attributes["gateway.route.reason"] == "requested"
    assert attributes["gateway.cache.hit"] is False
    assert attributes["gateway.cost_usd"] == pytest.approx(usage["cost_usd"])
    assert attributes["gateway.call_id"] == int(response.headers["X-Call-Id"])
    assert attributes["gateway.budget.warning"] is False
    assert attributes["http.response.status_code"] == 200


def test_a_cache_hit_shows_in_the_span_at_zero_cost(
    tmp_path: Path, provider: TracerProvider, exporter: InMemorySpanExporter
) -> None:
    gateway = client(tmp_path, provider, cache=PromptCache(60))
    gateway.post("/v1/chat", json=BODY)
    gateway.post("/v1/chat", json=BODY)
    miss, hit = exporter.get_finished_spans()
    assert miss.attributes is not None and hit.attributes is not None
    assert miss.attributes["gateway.cache.hit"] is False
    assert hit.attributes["gateway.cache.hit"] is True
    assert hit.attributes["gateway.cost_usd"] == 0.0


def test_a_blocked_call_is_an_error_span_with_the_reason(
    tmp_path: Path, provider: TracerProvider, exporter: InMemorySpanExporter
) -> None:
    budgets = BudgetConfig(teams={"support": Limit(hard_usd=Decimal("0.000001"))})
    gateway = client(tmp_path, provider, budgets=budgets)
    assert gateway.post("/v1/chat", json=BODY).status_code == 200  # spends past the limit
    assert gateway.post("/v1/chat", json=BODY).status_code == 429

    _, span = exporter.get_finished_spans()
    assert span.status.status_code is StatusCode.ERROR
    assert span.status.description is not None
    assert "Monthly budget exhausted" in span.status.description
    assert span.attributes is not None
    assert span.attributes["http.response.status_code"] == 429
    assert "gen_ai.response.model" not in span.attributes
    assert not span.events  # an expected refusal, not a crash with a stack trace


def test_the_gateway_does_not_touch_the_global_tracer_provider(
    tmp_path: Path, provider: TracerProvider, exporter: InMemorySpanExporter
) -> None:
    from opentelemetry import trace

    before = trace.get_tracer_provider()
    client(tmp_path, provider).post("/v1/chat", json=BODY)
    assert trace.get_tracer_provider() is before
