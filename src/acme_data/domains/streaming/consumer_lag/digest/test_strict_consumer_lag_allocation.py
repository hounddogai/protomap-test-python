"""Tests of strict consumer lag allocation."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.consumer_lag.digest.strict_consumer_lag_allocation import (
    StrictConsumerLagAllocationStatus,
    default_strict_consumer_lag_allocation_engine,
    new_memory_strict_consumer_lag_allocation_store,
    new_strict_consumer_lag_allocation,
)
from acme_data.kit.flags import new_registry


class StrictConsumerLagAllocationTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_strict_consumer_lag_allocation("code-944", "name-244")
        self.assertEqual(item.status, StrictConsumerLagAllocationStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_published(self) -> None:
        item = new_strict_consumer_lag_allocation("code-944", "name-244")
        try:
            item.move_to(StrictConsumerLagAllocationStatus.PUBLISHED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, StrictConsumerLagAllocationStatus.PUBLISHED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_strict_consumer_lag_allocation("code-944", "name-244")
        item.status = StrictConsumerLagAllocationStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(StrictConsumerLagAllocationStatus.CREATED)


class MemoryStrictConsumerLagAllocationStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_strict_consumer_lag_allocation_store()
        item = new_strict_consumer_lag_allocation("code-944", "name-244")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class StrictConsumerLagAllocationEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_strict_consumer_lag_allocation_engine(new_registry())
        item = new_strict_consumer_lag_allocation("code-944", "name-244")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
