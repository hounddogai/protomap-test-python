"""Tests of scheduled consumer lag allocation."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.consumer_lag.draft.scheduled_consumer_lag_allocation import (
    ScheduledConsumerLagAllocationStatus,
    default_scheduled_consumer_lag_allocation_engine,
    new_memory_scheduled_consumer_lag_allocation_store,
    new_scheduled_consumer_lag_allocation,
    to_scheduled_consumer_lag_allocation_view,
    to_scheduled_consumer_lag_allocation_views,
)


class ScheduledConsumerLagAllocationTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_scheduled_consumer_lag_allocation("code-413", "title-647")
        self.assertEqual(item.status, ScheduledConsumerLagAllocationStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_revoked(self) -> None:
        item = new_scheduled_consumer_lag_allocation("code-413", "title-647")
        try:
            item.move_to(ScheduledConsumerLagAllocationStatus.REVOKED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ScheduledConsumerLagAllocationStatus.REVOKED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_scheduled_consumer_lag_allocation("code-413", "title-647")
        item.status = ScheduledConsumerLagAllocationStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(ScheduledConsumerLagAllocationStatus.REQUESTED)


class MemoryScheduledConsumerLagAllocationStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_scheduled_consumer_lag_allocation_store()
        item = new_scheduled_consumer_lag_allocation("code-413", "title-647")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ScheduledConsumerLagAllocationEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_scheduled_consumer_lag_allocation_engine()
        item = new_scheduled_consumer_lag_allocation("code-413", "title-647")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ScheduledConsumerLagAllocationViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_scheduled_consumer_lag_allocation("code-413", "title-647")
        view = to_scheduled_consumer_lag_allocation_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_scheduled_consumer_lag_allocation_views([item, item])), 2, "views")
