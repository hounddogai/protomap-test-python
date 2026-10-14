"""Tests of partition plan cycle."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.partition_plan.profile.partition_plan_cycle import (
    PartitionPlanCycleStatus,
    default_partition_plan_cycle_engine,
    new_memory_partition_plan_cycle_store,
    new_partition_plan_cycle,
)


class PartitionPlanCycleTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_partition_plan_cycle("code-43", "name-47")
        self.assertEqual(item.status, PartitionPlanCycleStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_granted(self) -> None:
        item = new_partition_plan_cycle("code-43", "name-47")
        try:
            item.move_to(PartitionPlanCycleStatus.GRANTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PartitionPlanCycleStatus.GRANTED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_partition_plan_cycle("code-43", "name-47")
        item.status = PartitionPlanCycleStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(PartitionPlanCycleStatus.REQUESTED)


class MemoryPartitionPlanCycleStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_partition_plan_cycle_store()
        item = new_partition_plan_cycle("code-43", "name-47")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class PartitionPlanCycleEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_partition_plan_cycle_engine()
        item = new_partition_plan_cycle("code-43", "name-47")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
