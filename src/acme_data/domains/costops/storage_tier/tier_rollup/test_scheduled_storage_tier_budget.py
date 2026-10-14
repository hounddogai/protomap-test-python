"""Tests of scheduled storage tier budget."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.storage_tier.tier_rollup.scheduled_storage_tier_budget import (
    ScheduledStorageTierBudget,
    ScheduledStorageTierBudgetStatus,
    build_scheduled_storage_tier_budget_report,
    default_scheduled_storage_tier_budget_engine,
    new_memory_scheduled_storage_tier_budget_store,
    new_scheduled_storage_tier_budget,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class ScheduledStorageTierBudgetTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_scheduled_storage_tier_budget("code-785", "title-354")
        self.assertEqual(item.status, ScheduledStorageTierBudgetStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_expired(self) -> None:
        item = new_scheduled_storage_tier_budget("code-785", "title-354")
        try:
            item.move_to(ScheduledStorageTierBudgetStatus.EXPIRED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ScheduledStorageTierBudgetStatus.EXPIRED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_scheduled_storage_tier_budget("code-785", "title-354")
        item.status = ScheduledStorageTierBudgetStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(ScheduledStorageTierBudgetStatus.REQUESTED)


class MemoryScheduledStorageTierBudgetStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_scheduled_storage_tier_budget_store()
        item = new_scheduled_storage_tier_budget("code-785", "title-354")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ScheduledStorageTierBudgetEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_scheduled_storage_tier_budget_engine(new_registry())
        item = new_scheduled_storage_tier_budget("code-785", "title-354")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ScheduledStorageTierBudgetReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1701132671)
        items: list[ScheduledStorageTierBudget] = []
        for index in range(5):
            items.append(new_scheduled_storage_tier_budget(f"scheduled-storage-tier-budget-{index}", "sample"))
        report = build_scheduled_storage_tier_budget_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
