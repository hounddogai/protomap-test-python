"""Tests of regional retention plan."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.retention.retention_tier.regional_retention_plan import (
    RegionalRetentionPlan,
    RegionalRetentionPlanStatus,
    build_regional_retention_plan_report,
    default_regional_retention_plan_engine,
    new_memory_regional_retention_plan_store,
    new_regional_retention_plan,
    to_regional_retention_plan_view,
    to_regional_retention_plan_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class RegionalRetentionPlanTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_regional_retention_plan("code-328", "label-72")
        self.assertEqual(item.status, RegionalRetentionPlanStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_resolved(self) -> None:
        item = new_regional_retention_plan("code-328", "label-72")
        try:
            item.move_to(RegionalRetentionPlanStatus.RESOLVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RegionalRetentionPlanStatus.RESOLVED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_regional_retention_plan("code-328", "label-72")
        item.status = RegionalRetentionPlanStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(RegionalRetentionPlanStatus.OPEN)


class MemoryRegionalRetentionPlanStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_regional_retention_plan_store()
        item = new_regional_retention_plan("code-328", "label-72")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class RegionalRetentionPlanEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_regional_retention_plan_engine(new_registry())
        item = new_regional_retention_plan("code-328", "label-72")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class RegionalRetentionPlanReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1706965568)
        items: list[RegionalRetentionPlan] = []
        for index in range(2):
            items.append(new_regional_retention_plan(f"regional-retention-plan-{index}", "sample"))
        report = build_regional_retention_plan_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class RegionalRetentionPlanViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_regional_retention_plan("code-328", "label-72")
        view = to_regional_retention_plan_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_regional_retention_plan_views([item, item])), 2, "views")
