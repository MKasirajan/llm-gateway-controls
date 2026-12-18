"""LLM gateway controls: one place in front of the models where spend is attributed and governed.

The gateway runs entirely offline against a deterministic mock provider, so every
control can be read and tested without an API key.
"""

from importlib.metadata import PackageNotFoundError, version

try:
    __version__ = version("llm-gateway-controls")
except PackageNotFoundError:  # running from a source tree without installing
    __version__ = "0.0.0"

__all__ = ["__version__"]
