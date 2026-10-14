"""Tests of seasonal partition plan entry."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.partition_plan.plan_entry.seasonal_partition_plan_entry import (
    SeasonalPartitionPlanEntryStatus,
    default_seasonal_partition_plan_entry_engine,
    new_memory_seasonal_partition_plan_entry_store,
    new_seasonal_partition_plan_entry,
    to_seasonal_partition_plan_entry_view,
    to_seasonal_partition_plan_entry_views,
)
from acme_data.kit.flags import new_registry


class SeasonalPartitionPlanEntryTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_seasonal_partition_plan_entry("code-618", "title-141")
        self.assertEqual(item.status, SeasonalPartitionPlanEntryStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_scheduled(self) -> None:
        item = new_seasonal_partition_plan_entry("code-618", "title-141")
        try:
            item.move_to(SeasonalPartitionPlanEntryStatus.SCHEDULED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, SeasonalPartitionPlanEntryStatus.SCHEDULED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_seasonal_partition_plan_entry("code-618", "title-141")
        item.status = SeasonalPartitionPlanEntryStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(SeasonalPartitionPlanEntryStatus.PLANNED)


class MemorySeasonalPartitionPlanEntryStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_seasonal_partition_plan_entry_store()
        item = new_seasonal_partition_plan_entry("code-618", "title-141")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class SeasonalPartitionPlanEntryEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_seasonal_partition_plan_entry_engine(new_registry())
        item = new_seasonal_partition_plan_entry("code-618", "title-141")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class SeasonalPartitionPlanEntryViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_seasonal_partition_plan_entry("code-618", "title-141")
        view = to_seasonal_partition_plan_entry_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_seasonal_partition_plan_entry_views([item, item])), 2, "views")
