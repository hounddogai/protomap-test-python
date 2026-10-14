"""Tests of strict partition plan override."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.partition_plan.notice.strict_partition_plan_override import (
    StrictPartitionPlanOverrideStatus,
    default_strict_partition_plan_override_engine,
    new_memory_strict_partition_plan_override_store,
    new_strict_partition_plan_override,
)


class StrictPartitionPlanOverrideTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_strict_partition_plan_override("code-733", "label-592")
        self.assertEqual(item.status, StrictPartitionPlanOverrideStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_scheduled(self) -> None:
        item = new_strict_partition_plan_override("code-733", "label-592")
        try:
            item.move_to(StrictPartitionPlanOverrideStatus.SCHEDULED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, StrictPartitionPlanOverrideStatus.SCHEDULED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_strict_partition_plan_override("code-733", "label-592")
        item.status = StrictPartitionPlanOverrideStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(StrictPartitionPlanOverrideStatus.PLANNED)


class MemoryStrictPartitionPlanOverrideStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_strict_partition_plan_override_store()
        item = new_strict_partition_plan_override("code-733", "label-592")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class StrictPartitionPlanOverrideEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_strict_partition_plan_override_engine()
        item = new_strict_partition_plan_override("code-733", "label-592")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
