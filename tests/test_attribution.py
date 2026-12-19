import pytest

from llm_gateway_controls.attribution import (
    Attribution,
    MissingAttributionError,
    attribution_from_headers,
)

COMPLETE = {"X-Team": "support", "X-Product": "help-centre", "X-Use-Case": "parcel-tracking"}


def test_reads_all_three_headers() -> None:
    assert attribution_from_headers(COMPLETE) == Attribution(
        team="support", product="help-centre", use_case="parcel-tracking"
    )


def test_strips_surrounding_whitespace() -> None:
    headers = {**COMPLETE, "X-Team": "  support  "}
    assert attribution_from_headers(headers).team == "support"


@pytest.mark.parametrize("dropped", ["X-Team", "X-Product", "X-Use-Case"])
def test_each_header_is_required(dropped: str) -> None:
    headers = {name: value for name, value in COMPLETE.items() if name != dropped}
    with pytest.raises(MissingAttributionError) as raised:
        attribution_from_headers(headers)
    assert raised.value.missing == (dropped,)


def test_blank_values_count_as_missing() -> None:
    headers = {**COMPLETE, "X-Product": "   ", "X-Use-Case": ""}
    with pytest.raises(MissingAttributionError) as raised:
        attribution_from_headers(headers)
    assert raised.value.missing == ("X-Product", "X-Use-Case")


def test_error_message_names_what_is_missing_and_why() -> None:
    with pytest.raises(MissingAttributionError, match=r"X-Team, X-Product, X-Use-Case\.") as raised:
        attribution_from_headers({})
    assert "charged back" in str(raised.value)
