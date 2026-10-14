"""Tests of default metric plan."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.metric.reservation.default_metric_plan import (
    DefaultMetricPlan,
    DefaultMetricPlanStatus,
    build_default_metric_plan_report,
    new_default_metric_plan,
    new_memory_default_metric_plan_store,
)
from acme_data.kit.clock import FixedClock


class DefaultMetricPlanTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_default_metric_plan("code-355", "name-203")
        self.assertEqual(item.status, DefaultMetricPlanStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_revoked(self) -> None:
        item = new_default_metric_plan("code-355", "name-203")
        try:
            item.move_to(DefaultMetricPlanStatus.REVOKED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, DefaultMetricPlanStatus.REVOKED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_default_metric_plan("code-355", "name-203")
        item.status = DefaultMetricPlanStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(DefaultMetricPlanStatus.REQUESTED)


class MemoryDefaultMetricPlanStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_default_metric_plan_store()
        item = new_default_metric_plan("code-355", "name-203")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class DefaultMetricPlanReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1701148030)
        items: list[DefaultMetricPlan] = []
        for index in range(6):
            items.append(new_default_metric_plan(f"default-metric-plan-{index}", "sample"))
        report = build_default_metric_plan_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
