"""An exact-match prompt cache with a time-to-live.

A repeated prompt is answered from memory instead of the model, so it costs
nothing. "Exact match" means the same model tier and the same messages, role and
text, character for character; there is no fuzzy or semantic matching.

Entries are scoped to the team that made the call, so one team is never served a
reply that was generated for another. The cache lives in the gateway process and
is lost on restart. When it is full, the entry closest to expiry is dropped.
"""

from __future__ import annotations

import hashlib
import json
import threading
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass

from llm_gateway_controls.schemas import Message

DEFAULT_MAX_ENTRIES = 10_000


@dataclass(frozen=True, slots=True)
class CachedReply:
    """A reply worth keeping: the text and the token counts it was generated with."""

    content: str
    prompt_tokens: int
    completion_tokens: int


def cache_key(team: str, tier: str, messages: Sequence[Message]) -> str:
    """A stable digest of everything that has to match exactly for a hit."""
    payload = json.dumps(
        [team, tier, [[message.role, message.content] for message in messages]],
        ensure_ascii=False,
        separators=(",", ":"),
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


class PromptCache:
    """Thread-safe in-memory cache; entries expire ``ttl_seconds`` after they are stored."""

    def __init__(
        self,
        ttl_seconds: float,
        *,
        max_entries: int = DEFAULT_MAX_ENTRIES,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        if ttl_seconds <= 0:
            raise ValueError("ttl_seconds must be positive.")
        if max_entries < 1:
            raise ValueError("max_entries must be at least 1.")
        self.ttl_seconds = ttl_seconds
        self.max_entries = max_entries
        self._clock = clock
        self._entries: dict[str, tuple[float, CachedReply]] = {}
        self._lock = threading.Lock()

    def __len__(self) -> int:
        with self._lock:
            self._evict_expired(self._clock())
            return len(self._entries)

    def get(self, key: str) -> CachedReply | None:
        """The cached reply for ``key``, or ``None`` if there is none or it has expired."""
        now = self._clock()
        with self._lock:
            entry = self._entries.get(key)
            if entry is None:
                return None
            expires_at, reply = entry
            if now >= expires_at:
                del self._entries[key]
                return None
            return reply

    def put(self, key: str, reply: CachedReply) -> None:
        """Store ``reply`` until the TTL runs out."""
        now = self._clock()
        with self._lock:
            self._evict_expired(now)
            self._entries.pop(key, None)
            if len(self._entries) >= self.max_entries:
                soonest = min(self._entries, key=lambda k: self._entries[k][0])
                del self._entries[soonest]
            self._entries[key] = (now + self.ttl_seconds, reply)

    def _evict_expired(self, now: float) -> None:
        expired = [key for key, (expires_at, _) in self._entries.items() if now >= expires_at]
        for key in expired:
            del self._entries[key]
