"""Request and response bodies for the gateway's chat route."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

Role = Literal["system", "user", "assistant"]


class Message(BaseModel):
    """One turn of a conversation."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    role: Role
    content: str = Field(min_length=1)


class ChatRequest(BaseModel):
    """What a caller sends to ``POST /v1/chat``."""

    model_config = ConfigDict(extra="forbid")

    model: str = Field(min_length=1, description="Model tier to call, e.g. 'economy'.")
    messages: list[Message] = Field(min_length=1)


class Usage(BaseModel):
    """Tokens counted for one call, and what they cost."""

    model_config = ConfigDict(frozen=True)

    prompt_tokens: int = Field(ge=0)
    completion_tokens: int = Field(ge=0)
    total_tokens: int = Field(ge=0)
    cost_usd: float = Field(ge=0, description="Cost of this call in US dollars.")


class ChatResponse(BaseModel):
    """What the gateway returns for a successful call."""

    model_config = ConfigDict(frozen=True)

    model: str
    message: Message
    usage: Usage
