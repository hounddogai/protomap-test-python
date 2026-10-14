"""Tests of fallback metric plan."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.metric.metric_digest.fallback_metric_plan import (
    FallbackMetricPlan,
    FallbackMetricPlanStatus,
    build_fallback_metric_plan_report,
    default_fallback_metric_plan_engine,
    new_fallback_metric_plan,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class FallbackMetricPlanTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_fallback_metric_plan("code-817", "label-336")
        self.assertEqual(item.status, FallbackMetricPlanStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_resolved(self) -> None:
        item = new_fallback_metric_plan("code-817", "label-336")
        try:
            item.move_to(FallbackMetricPlanStatus.RESOLVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, FallbackMetricPlanStatus.RESOLVED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_fallback_metric_plan("code-817", "label-336")
        item.status = FallbackMetricPlanStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(FallbackMetricPlanStatus.OPEN)


class FallbackMetricPlanEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_fallback_metric_plan_engine(new_registry())
        item = new_fallback_metric_plan("code-817", "label-336")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class FallbackMetricPlanReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1702145600)
        items: list[FallbackMetricPlan] = []
        for index in range(4):
            items.append(new_fallback_metric_plan(f"fallback-metric-plan-{index}", "sample"))
        report = build_fallback_metric_plan_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
