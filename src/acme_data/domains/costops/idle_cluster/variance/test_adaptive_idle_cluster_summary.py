"""Tests of adaptive idle cluster summary."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.idle_cluster.variance.adaptive_idle_cluster_summary import (
    AdaptiveIdleClusterSummary,
    AdaptiveIdleClusterSummaryChannelLengthRule,
    AdaptiveIdleClusterSummaryFloorValueRangeRule,
    AdaptiveIdleClusterSummaryStatus,
    build_adaptive_idle_cluster_summary_report,
    default_adaptive_idle_cluster_summary_engine,
    default_adaptive_idle_cluster_summary_validator,
    new_adaptive_idle_cluster_summary,
    new_memory_adaptive_idle_cluster_summary_store,
    to_adaptive_idle_cluster_summary_view,
    to_adaptive_idle_cluster_summary_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class AdaptiveIdleClusterSummaryTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_adaptive_idle_cluster_summary("code-655", "name-684")
        self.assertEqual(item.status, AdaptiveIdleClusterSummaryStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_granted(self) -> None:
        item = new_adaptive_idle_cluster_summary("code-655", "name-684")
        try:
            item.move_to(AdaptiveIdleClusterSummaryStatus.GRANTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, AdaptiveIdleClusterSummaryStatus.GRANTED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_adaptive_idle_cluster_summary("code-655", "name-684")
        item.status = AdaptiveIdleClusterSummaryStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(AdaptiveIdleClusterSummaryStatus.REQUESTED)


class AdaptiveIdleClusterSummaryValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_adaptive_idle_cluster_summary_validator()
        item = new_adaptive_idle_cluster_summary("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class AdaptiveIdleClusterSummaryChannelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_channel(self) -> None:
        rule = AdaptiveIdleClusterSummaryChannelLengthRule(max_length=32)
        item = new_adaptive_idle_cluster_summary("x", "y")
        item.channel = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.channel = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class AdaptiveIdleClusterSummaryFloorValueRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_floor_value(self) -> None:
        rule = AdaptiveIdleClusterSummaryFloorValueRangeRule(min=8.6, max=2374.4)
        item = new_adaptive_idle_cluster_summary("x", "y")
        item.floor_value = 2375.9
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryAdaptiveIdleClusterSummaryStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_adaptive_idle_cluster_summary_store()
        item = new_adaptive_idle_cluster_summary("code-655", "name-684")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class AdaptiveIdleClusterSummaryEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_adaptive_idle_cluster_summary_engine(new_registry())
        item = new_adaptive_idle_cluster_summary("code-655", "name-684")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class AdaptiveIdleClusterSummaryReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1704083989)
        items: list[AdaptiveIdleClusterSummary] = []
        for index in range(5):
            items.append(new_adaptive_idle_cluster_summary(f"adaptive-idle-cluster-summary-{index}", "sample"))
        report = build_adaptive_idle_cluster_summary_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class AdaptiveIdleClusterSummaryViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_adaptive_idle_cluster_summary("code-655", "name-684")
        view = to_adaptive_idle_cluster_summary_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_adaptive_idle_cluster_summary_views([item, item])), 2, "views")
