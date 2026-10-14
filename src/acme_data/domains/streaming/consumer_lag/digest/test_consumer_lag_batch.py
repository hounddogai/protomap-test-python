"""Tests of consumer lag batch."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.consumer_lag.digest.consumer_lag_batch import (
    ConsumerLagBatchStatus,
    default_consumer_lag_batch_engine,
    new_consumer_lag_batch,
    new_memory_consumer_lag_batch_store,
    to_consumer_lag_batch_view,
    to_consumer_lag_batch_views,
)


class ConsumerLagBatchTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_consumer_lag_batch("code-125", "title-507")
        self.assertEqual(item.status, ConsumerLagBatchStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_stopped(self) -> None:
        item = new_consumer_lag_batch("code-125", "title-507")
        try:
            item.move_to(ConsumerLagBatchStatus.STOPPED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ConsumerLagBatchStatus.STOPPED, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_consumer_lag_batch("code-125", "title-507")
        item.status = ConsumerLagBatchStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(ConsumerLagBatchStatus.IDLE)


class MemoryConsumerLagBatchStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_consumer_lag_batch_store()
        item = new_consumer_lag_batch("code-125", "title-507")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ConsumerLagBatchEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_consumer_lag_batch_engine()
        item = new_consumer_lag_batch("code-125", "title-507")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ConsumerLagBatchViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_consumer_lag_batch("code-125", "title-507")
        view = to_consumer_lag_batch_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_consumer_lag_batch_views([item, item])), 2, "views")
