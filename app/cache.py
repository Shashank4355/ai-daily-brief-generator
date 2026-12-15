"""Tiny in-process TTL cache.

Keys are built from *shared* dimensions (a rounded geo cell for weather, a
normalized topic for news), not from the user. Two users in the same city who
both follow "AI" share one weather fetch and one news fetch. In production
this would be Redis; the keying strategy is what matters.
"""

from __future__ import annotations

import time
from threading import Lock
from typing import Any


class TTLCache:
    def __init__(self, max_items: int = 2048) -> None:
        self._data: dict[str, tuple[float, Any]] = {}
        self._lock = Lock()
        self._max = max_items

    def get(self, key: str) -> Any | None:
        with self._lock:
            hit = self._data.get(key)
            if not hit:
                return None
            expires, value = hit
            if expires < time.monotonic():
                self._data.pop(key, None)
                return None
            return value

    def set(self, key: str, value: Any, ttl_s: float) -> None:
        with self._lock:
            if len(self._data) >= self._max:
                # drop the entry closest to expiry
                oldest = min(self._data, key=lambda k: self._data[k][0])
                self._data.pop(oldest, None)
            self._data[key] = (time.monotonic() + ttl_s, value)

    def clear(self) -> None:
        with self._lock:
            self._data.clear()


fetch_cache = TTLCache()
brief_store = TTLCache(max_items=500)
