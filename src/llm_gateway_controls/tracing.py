"""OpenTelemetry traces: one span per gateway call.

Where the spans go is set by ``GATEWAY_TRACES``:

- ``console`` (the default) prints each finished span as one line of JSON to
  standard output, so traces work with nothing else installed.
- ``otlp`` sends spans over OTLP/HTTP to any OpenTelemetry backend. It needs the
  optional exporter (``uv sync --extra otlp``) and reads the standard
  ``OTEL_EXPORTER_OTLP_ENDPOINT`` and ``OTEL_EXPORTER_OTLP_HEADERS`` variables.
- ``off`` records nothing.

The gateway keeps its own tracer provider rather than replacing the global one,
so it can sit inside an application that already configures OpenTelemetry.
"""

from __future__ import annotations

import importlib
import os
import sys
from collections.abc import Mapping
from typing import Final, TextIO, cast

from opentelemetry.sdk.resources import SERVICE_NAME, Resource
from opentelemetry.sdk.trace import ReadableSpan, TracerProvider
from opentelemetry.sdk.trace.export import (
    BatchSpanProcessor,
    ConsoleSpanExporter,
    SimpleSpanProcessor,
    SpanExporter,
)

TRACES_ENV: Final = "GATEWAY_TRACES"
EXPORTERS: Final = ("console", "otlp", "off")
DEFAULT_EXPORTER: Final = "console"
SERVICE: Final = "llm-gateway-controls"
_OTLP_MODULE: Final = "opentelemetry.exporter.otlp.proto.http.trace_exporter"

# Span name and attribute keys. Model and token attributes follow the OpenTelemetry
# GenAI semantic conventions; the gateway's own controls use the ``gateway.`` prefix.
SPAN_NAME: Final = "gateway.chat"
OPERATION: Final = "gen_ai.operation.name"
REQUEST_MODEL: Final = "gen_ai.request.model"
RESPONSE_MODEL: Final = "gen_ai.response.model"
INPUT_TOKENS: Final = "gen_ai.usage.input_tokens"
OUTPUT_TOKENS: Final = "gen_ai.usage.output_tokens"
HTTP_STATUS: Final = "http.response.status_code"
TEAM: Final = "gateway.team"
PRODUCT: Final = "gateway.product"
USE_CASE: Final = "gateway.use_case"
ROUTE_REASON: Final = "gateway.route.reason"
CACHE_HIT: Final = "gateway.cache.hit"
COST_USD: Final = "gateway.cost_usd"
CALL_ID: Final = "gateway.call_id"
BUDGET_WARNING: Final = "gateway.budget.warning"


class TracingConfigError(ValueError):
    """Raised when ``GATEWAY_TRACES`` asks for something that cannot be set up."""


def _one_line(span: ReadableSpan) -> str:
    return str(span.to_json(indent=None)) + "\n"


def _otlp_exporter() -> SpanExporter:
    try:
        module = importlib.import_module(_OTLP_MODULE)
    except ModuleNotFoundError as error:
        raise TracingConfigError(
            f"{TRACES_ENV}=otlp needs the OTLP exporter. "
            "Install it with `uv sync --extra otlp` "
            "(or `pip install 'llm-gateway-controls[otlp]'`)."
        ) from error
    return cast(SpanExporter, module.OTLPSpanExporter())


def build_tracer_provider(
    exporter: str = DEFAULT_EXPORTER, *, out: TextIO | None = None
) -> TracerProvider:
    """A tracer provider that sends the gateway's spans to ``exporter``.

    ``out`` is where the console exporter writes; it defaults to standard output.
    """
    if exporter not in EXPORTERS:
        raise TracingConfigError(
            f"{TRACES_ENV} must be one of {', '.join(EXPORTERS)}, got {exporter!r}."
        )
    provider = TracerProvider(resource=Resource.create({SERVICE_NAME: SERVICE}))
    if exporter == "console":
        console = ConsoleSpanExporter(out=out or sys.stdout, formatter=_one_line)
        provider.add_span_processor(SimpleSpanProcessor(console))
    elif exporter == "otlp":
        provider.add_span_processor(BatchSpanProcessor(_otlp_exporter()))
    return provider


def tracer_provider_from_env(environ: Mapping[str, str] = os.environ) -> TracerProvider:
    """Build the tracer provider ``GATEWAY_TRACES`` asks for (``console`` when unset)."""
    choice = environ.get(TRACES_ENV, DEFAULT_EXPORTER).strip().lower() or DEFAULT_EXPORTER
    return build_tracer_provider(choice)
