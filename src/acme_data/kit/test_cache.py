"""Tests of cache."""

from __future__ import annotations

import unittest

from acme_data.kit.cache import TtlCache, new_ttl_cache
from acme_data.kit.clock import FixedClock, StepClock


class CacheTests(unittest.TestCase):
    def test_evicts_the_oldest_entry(self) -> None:
        cache: TtlCache[str] = new_ttl_cache(2, 60, FixedClock(at=1000))
        cache.put("a", "1")
        cache.put("b", "2")
        cache.put("c", "3")
        self.assertEqual(cache.size(), 2, "size")

    def test_forgets_expired_entries(self) -> None:
        clock = StepClock(current=0, step=100)
        cache: TtlCache[str] = new_ttl_cache(8, 150, clock)
        cache.put("key", "value")
        self.assertEqual(cache.purge_expired(), 0, "purged early")
        self.assertEqual(cache.purge_expired(), 1, "purged late")
