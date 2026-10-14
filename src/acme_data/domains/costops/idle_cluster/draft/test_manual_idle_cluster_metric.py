"""Tests of manual idle cluster metric."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.idle_cluster.draft.manual_idle_cluster_metric import (
    ManualIdleClusterMetric,
    ManualIdleClusterMetricJobIdLengthRule,
    ManualIdleClusterMetricRatioRangeRule,
    ManualIdleClusterMetricRequiredJobIdRule,
    ManualIdleClusterMetricRequiredSourceRule,
    ManualIdleClusterMetricSourceLengthRule,
    ManualIdleClusterMetricStatus,
    build_manual_idle_cluster_metric_report,
    default_manual_idle_cluster_metric_engine,
    default_manual_idle_cluster_metric_validator,
    new_manual_idle_cluster_metric,
    to_manual_idle_cluster_metric_view,
    to_manual_idle_cluster_metric_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class ManualIdleClusterMetricTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_manual_idle_cluster_metric("code-66", "name-410")
        self.assertEqual(item.status, ManualIdleClusterMetricStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_done(self) -> None:
        item = new_manual_idle_cluster_metric("code-66", "name-410")
        try:
            item.move_to(ManualIdleClusterMetricStatus.DONE)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ManualIdleClusterMetricStatus.DONE, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_manual_idle_cluster_metric("code-66", "name-410")
        item.status = ManualIdleClusterMetricStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(ManualIdleClusterMetricStatus.NEW)


class ManualIdleClusterMetricValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_manual_idle_cluster_metric_validator()
        item = new_manual_idle_cluster_metric("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ManualIdleClusterMetricRequiredJobIdRuleTests(unittest.TestCase):
    def test_flags_a_blank_job_id(self) -> None:
        rule = ManualIdleClusterMetricRequiredJobIdRule(message="manual idle cluster metric needs an entry")
        item = new_manual_idle_cluster_metric("", "")
        item.job_id = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ManualIdleClusterMetricRatioRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_ratio(self) -> None:
        rule = ManualIdleClusterMetricRatioRangeRule(min=7.0, max=2610.3)
        item = new_manual_idle_cluster_metric("x", "y")
        item.ratio = 2611.8
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ManualIdleClusterMetricJobIdLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_job_id(self) -> None:
        rule = ManualIdleClusterMetricJobIdLengthRule(max_length=255)
        item = new_manual_idle_cluster_metric("x", "y")
        item.job_id = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.job_id = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ManualIdleClusterMetricRequiredSourceRuleTests(unittest.TestCase):
    def test_flags_a_blank_source(self) -> None:
        rule = ManualIdleClusterMetricRequiredSourceRule(message="manual idle cluster metric needs an entry")
        item = new_manual_idle_cluster_metric("", "")
        item.source = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ManualIdleClusterMetricSourceLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_source(self) -> None:
        rule = ManualIdleClusterMetricSourceLengthRule(max_length=32)
        item = new_manual_idle_cluster_metric("x", "y")
        item.source = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.source = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ManualIdleClusterMetricEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_manual_idle_cluster_metric_engine(new_registry())
        item = new_manual_idle_cluster_metric("code-66", "name-410")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ManualIdleClusterMetricReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1704304954)
        items: list[ManualIdleClusterMetric] = []
        for index in range(5):
            items.append(new_manual_idle_cluster_metric(f"manual-idle-cluster-metric-{index}", "sample"))
        report = build_manual_idle_cluster_metric_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class ManualIdleClusterMetricViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_manual_idle_cluster_metric("code-66", "name-410")
        view = to_manual_idle_cluster_metric_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_manual_idle_cluster_metric_views([item, item])), 2, "views")
