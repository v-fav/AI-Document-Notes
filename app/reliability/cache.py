from __future__ import annotations

import copy
import hashlib
import json
import threading
import time
from collections import OrderedDict
from typing import Any


class PageExtractionCache:
    """Bounded in-memory TTL cache for deterministic document extraction only."""

    def __init__(self, ttl_seconds: int = 900, max_entries: int = 32):
        self.ttl_seconds = max(0.01, ttl_seconds)
        self.max_entries = max(1, max_entries)
        self._items: OrderedDict[str, tuple[float, Any]] = OrderedDict()
        self._lock = threading.RLock()
        self.hits = 0
        self.misses = 0

    @staticmethod
    def make_key(content: bytes, extension: str, *, max_pages: int, max_text_chars: int, cache_owner: str = "local-single-user") -> str:
        payload = {
            "owner": cache_owner,
            "content_sha256": hashlib.sha256(content).hexdigest(),
            "extension": extension.lower(),
            "extractor_version": "extract-v1",
            "max_pages": max_pages,
            "max_text_chars": max_text_chars,
        }
        raw = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
        return hashlib.sha256(raw.encode("utf-8")).hexdigest()

    def get(self, key: str):
        now = time.monotonic()
        with self._lock:
            item = self._items.get(key)
            if item is None:
                self.misses += 1
                return None
            expires_at, value = item
            if expires_at <= now:
                self._items.pop(key, None)
                self.misses += 1
                return None
            self._items.move_to_end(key)
            self.hits += 1
            return copy.deepcopy(value)

    def set(self, key: str, value: Any) -> None:
        with self._lock:
            self._items[key] = (time.monotonic() + self.ttl_seconds, copy.deepcopy(value))
            self._items.move_to_end(key)
            while len(self._items) > self.max_entries:
                self._items.popitem(last=False)

    def stats(self) -> dict[str, int]:
        with self._lock:
            now = time.monotonic()
            expired = [key for key, (expires, _) in self._items.items() if expires <= now]
            for key in expired:
                self._items.pop(key, None)
            return {"cache_entries": len(self._items), "cache_hits": self.hits, "cache_misses": self.misses}
