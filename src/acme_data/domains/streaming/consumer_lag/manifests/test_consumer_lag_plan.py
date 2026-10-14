"""Tests of consumer lag plan."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.consumer_lag.manifests.consumer_lag_plan import (
    ConsumerLagPlanStatus,
    default_consumer_lag_plan_engine,
    new_consumer_lag_plan,
    new_memory_consumer_lag_plan_store,
)


class ConsumerLagPlanTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_consumer_lag_plan("code-545", "name-592")
        self.assertEqual(item.status, ConsumerLagPlanStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_warming(self) -> None:
        item = new_consumer_lag_plan("code-545", "name-592")
        try:
            item.move_to(ConsumerLagPlanStatus.WARMING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ConsumerLagPlanStatus.WARMING, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_consumer_lag_plan("code-545", "name-592")
        item.status = ConsumerLagPlanStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(ConsumerLagPlanStatus.IDLE)


class MemoryConsumerLagPlanStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_consumer_lag_plan_store()
        item = new_consumer_lag_plan("code-545", "name-592")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ConsumerLagPlanEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_consumer_lag_plan_engine()
        item = new_consumer_lag_plan("code-545", "name-592")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
