from importlib.metadata import version

import llm_gateway_controls


def test_package_exposes_version() -> None:
    assert llm_gateway_controls.__version__ == version("llm-gateway-controls")
