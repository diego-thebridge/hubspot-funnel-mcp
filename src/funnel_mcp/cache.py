"""Freshness stamps and an in-process response cache.

Every response carries `data_as_of` and `age_minutes`, cached or not. When a
model says "conversion dropped 6 points", the reader should be able to see how
old that number is without asking.

The cache lives in process memory only, on purpose: some tools return names of
people and deals, and those should never land in a cache table somewhere.
On a scale-to-zero host this means a cold start recomputes, which is fine.
"""

from __future__ import annotations

import functools
import hashlib
import inspect
import json
import threading
from collections.abc import Callable
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from funnel_mcp import config
from funnel_mcp.timeutil import now_utc


def _now_local() -> datetime:
    return now_utc().astimezone(ZoneInfo(config.load_config()["timezone"]))


def question_key(fn: Callable, args: tuple, kwargs: dict, day: str) -> str:
    """Stable hash of (tool, arguments with defaults applied, local day).

    With defaults applied, `tool()` and `tool(segment=None)` are the same
    question. The local day is part of the key, so an answer about "today"
    never survives midnight even if the TTL hasn't expired.
    """
    bound = inspect.signature(fn).bind(*args, **kwargs)
    bound.apply_defaults()
    raw = json.dumps({"tool": fn.__name__, "args": bound.arguments, "day": day},
                     sort_keys=True, default=str)
    return hashlib.sha256(raw.encode()).hexdigest()


class ResponseCache:
    def __init__(self, minutes: int) -> None:
        self.ttl = timedelta(minutes=minutes)
        self._data: dict[str, tuple[datetime, dict]] = {}
        self._lock = threading.Lock()

    def get(self, key: str, now: datetime) -> tuple[datetime, dict] | None:
        with self._lock:
            hit = self._data.get(key)
            if hit and now - hit[0] <= self.ttl:
                return hit
            self._data.pop(key, None)
            return None

    def put(self, key: str, at: datetime, value: dict) -> None:
        with self._lock:
            self._data[key] = (at, value)


def with_freshness(fn: Callable[..., dict], cache: ResponseCache | None = None):
    """Wrap a tool: add freshness stamps and, optionally, cache the answer."""

    @functools.wraps(fn)  # FastMCP reads the signature through __wrapped__
    def wrapped(*args, **kwargs) -> dict:
        now = _now_local()
        key = question_key(fn, args, kwargs, now.date().isoformat())
        if cache and (hit := cache.get(key, now)):
            at, value = hit
            return {**value, "data_as_of": at.isoformat(timespec="seconds"),
                    "age_minutes": int((now - at).total_seconds() // 60)}
        value = fn(*args, **kwargs)
        if cache and "error" not in value:
            cache.put(key, now, value)
        return {**value, "data_as_of": now.isoformat(timespec="seconds"), "age_minutes": 0}

    return wrapped
