"""Exact-match cache: same team, tier and messages hit until the TTL runs out."""

import pytest

from llm_gateway_controls.cache import CachedReply, PromptCache, cache_key
from llm_gateway_controls.schemas import Message

REPLY = CachedReply(content="[economy] You said: hi", prompt_tokens=1, completion_tokens=6)
HI = [Message(role="user", content="hi")]


class FakeClock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


def test_a_stored_reply_is_returned_before_the_ttl() -> None:
    clock = FakeClock()
    cache = PromptCache(60, clock=clock)
    cache.put("k", REPLY)
    clock.now += 59.9
    assert cache.get("k") == REPLY


def test_a_reply_expires_at_the_ttl() -> None:
    clock = FakeClock()
    cache = PromptCache(60, clock=clock)
    cache.put("k", REPLY)
    clock.now += 60
    assert cache.get("k") is None
    assert len(cache) == 0


def test_an_unknown_key_misses() -> None:
    assert PromptCache(60).get("nope") is None


def test_storing_again_restarts_the_ttl() -> None:
    clock = FakeClock()
    cache = PromptCache(60, clock=clock)
    cache.put("k", REPLY)
    clock.now += 50
    cache.put("k", REPLY)
    clock.now += 50
    assert cache.get("k") == REPLY


def test_when_full_the_entry_closest_to_expiry_is_dropped() -> None:
    clock = FakeClock()
    cache = PromptCache(60, max_entries=2, clock=clock)
    cache.put("old", REPLY)
    clock.now += 1
    cache.put("newer", REPLY)
    cache.put("newest", REPLY)
    assert cache.get("old") is None
    assert cache.get("newer") == REPLY
    assert cache.get("newest") == REPLY


def test_the_key_depends_on_team_tier_and_every_message() -> None:
    base = cache_key("support", "economy", HI)
    assert cache_key("support", "economy", [Message(role="user", content="hi")]) == base
    assert cache_key("marketing", "economy", HI) != base
    assert cache_key("support", "premium", HI) != base
    assert cache_key("support", "economy", [Message(role="system", content="hi")]) != base
    assert cache_key("support", "economy", [Message(role="user", content="hi ")]) != base


@pytest.mark.parametrize(("ttl", "max_entries"), [(0, 1), (-1, 1), (60, 0)])
def test_bad_settings_are_refused(ttl: float, max_entries: int) -> None:
    with pytest.raises(ValueError):
        PromptCache(ttl, max_entries=max_entries)
