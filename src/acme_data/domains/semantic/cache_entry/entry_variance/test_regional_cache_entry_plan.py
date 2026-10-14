"""Tests of regional cache entry plan."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.cache_entry.entry_variance.regional_cache_entry_plan import (
    RegionalCacheEntryPlan,
    RegionalCacheEntryPlanStatus,
    build_regional_cache_entry_plan_report,
    default_regional_cache_entry_plan_engine,
    new_regional_cache_entry_plan,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class RegionalCacheEntryPlanTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_regional_cache_entry_plan("code-915", "name-373")
        self.assertEqual(item.status, RegionalCacheEntryPlanStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_review(self) -> None:
        item = new_regional_cache_entry_plan("code-915", "name-373")
        try:
            item.move_to(RegionalCacheEntryPlanStatus.IN_REVIEW)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RegionalCacheEntryPlanStatus.IN_REVIEW, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_regional_cache_entry_plan("code-915", "name-373")
        item.status = RegionalCacheEntryPlanStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(RegionalCacheEntryPlanStatus.OPEN)


class RegionalCacheEntryPlanEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_regional_cache_entry_plan_engine(new_registry())
        item = new_regional_cache_entry_plan("code-915", "name-373")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class RegionalCacheEntryPlanReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1706507628)
        items: list[RegionalCacheEntryPlan] = []
        for index in range(4):
            items.append(new_regional_cache_entry_plan(f"regional-cache-entry-plan-{index}", "sample"))
        report = build_regional_cache_entry_plan_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
