"""The gateway: a FastAPI app with one chat route that forwards to a provider.

Run it locally with::

    uv run uvicorn llm_gateway_controls.app:app --reload
"""

from __future__ import annotations

from fastapi import FastAPI, HTTPException, status

from llm_gateway_controls import __version__
from llm_gateway_controls.providers import MockProvider, Provider, UnknownModelError
from llm_gateway_controls.schemas import ChatRequest, ChatResponse, Message, Usage

# Costs are computed exactly with Decimal and rounded only when reported.
COST_DECIMAL_PLACES = 8


def create_app(provider: Provider | None = None) -> FastAPI:
    """Build a gateway that forwards chat calls to ``provider`` (the mock by default)."""
    backend: Provider = provider if provider is not None else MockProvider()
    gateway = FastAPI(title="llm-gateway-controls", version=__version__)

    @gateway.post("/v1/chat", response_model=ChatResponse)
    def chat(request: ChatRequest) -> ChatResponse:
        try:
            completion = backend.complete(request.model, request.messages)
        except UnknownModelError as error:
            raise HTTPException(status.HTTP_400_BAD_REQUEST, detail=str(error)) from error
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
