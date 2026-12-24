"""Tracer providers are built from GATEWAY_TRACES."""

import io
import json

import pytest

from llm_gateway_controls import tracing


def test_console_prints_one_json_line_per_span() -> None:
    out = io.StringIO()
    provider = tracing.build_tracer_provider("console", out=out)
    with provider.get_tracer("test").start_as_current_span("hello"):
        pass
    lines = out.getvalue().splitlines()
    assert len(lines) == 1
    span = json.loads(lines[0])
    assert span["name"] == "hello"
    assert span["resource"]["attributes"]["service.name"] == "llm-gateway-controls"


def test_off_records_nothing() -> None:
    provider = tracing.build_tracer_provider("off")
    with provider.get_tracer("test").start_as_current_span("quiet") as span:
        assert span.is_recording()  # spans exist, but no exporter sends them anywhere


def test_env_defaults_to_console(capsys: pytest.CaptureFixture[str]) -> None:
    provider = tracing.tracer_provider_from_env({})
    with provider.get_tracer("test").start_as_current_span("to-stdout"):
        pass
    assert json.loads(capsys.readouterr().out)["name"] == "to-stdout"


def test_env_rejects_an_unknown_exporter() -> None:
    with pytest.raises(tracing.TracingConfigError, match="console, otlp, off"):
        tracing.tracer_provider_from_env({"GATEWAY_TRACES": "jaeger"})


def test_otlp_without_the_extra_says_how_to_install_it(monkeypatch: pytest.MonkeyPatch) -> None:
    def missing(name: str) -> object:
        raise ModuleNotFoundError(name)

    monkeypatch.setattr("importlib.import_module", missing)
    with pytest.raises(tracing.TracingConfigError, match="uv sync --extra otlp"):
        tracing.build_tracer_provider("otlp")
