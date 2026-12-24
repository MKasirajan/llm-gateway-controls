"""Shared test setup."""

import pytest


@pytest.fixture(autouse=True)
def _quiet_traces(monkeypatch: pytest.MonkeyPatch) -> None:
    """Keep the console span exporter out of test output unless a test asks for it."""
    monkeypatch.setenv("GATEWAY_TRACES", "off")
