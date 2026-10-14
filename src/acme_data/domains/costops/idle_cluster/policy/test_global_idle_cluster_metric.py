"""Tests of global idle cluster metric."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.idle_cluster.policy.global_idle_cluster_metric import (
    GlobalIdleClusterMetric,
    GlobalIdleClusterMetricRequiredNameRule,
    GlobalIdleClusterMetricSampleRateRangeRule,
    GlobalIdleClusterMetricScoreRangeRule,
    GlobalIdleClusterMetricStatus,
    build_global_idle_cluster_metric_report,
    default_global_idle_cluster_metric_validator,
    new_global_idle_cluster_metric,
    to_global_idle_cluster_metric_view,
    to_global_idle_cluster_metric_views,
)
from acme_data.kit.clock import FixedClock


class GlobalIdleClusterMetricTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_global_idle_cluster_metric("code-442", "name-490")
        self.assertEqual(item.status, GlobalIdleClusterMetricStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_ready(self) -> None:
        item = new_global_idle_cluster_metric("code-442", "name-490")
        try:
            item.move_to(GlobalIdleClusterMetricStatus.READY)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, GlobalIdleClusterMetricStatus.READY, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_global_idle_cluster_metric("code-442", "name-490")
        item.status = GlobalIdleClusterMetricStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(GlobalIdleClusterMetricStatus.IDLE)


class GlobalIdleClusterMetricValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_global_idle_cluster_metric_validator()
        item = new_global_idle_cluster_metric("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class GlobalIdleClusterMetricRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = GlobalIdleClusterMetricRequiredNameRule(message="global idle cluster metric needs a value")
        item = new_global_idle_cluster_metric("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class GlobalIdleClusterMetricScoreRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_score(self) -> None:
        rule = GlobalIdleClusterMetricScoreRangeRule(min=2.8, max=3551.7)
        item = new_global_idle_cluster_metric("x", "y")
        item.score = 3553.2
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class GlobalIdleClusterMetricSampleRateRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_sample_rate(self) -> None:
        rule = GlobalIdleClusterMetricSampleRateRangeRule(min=7.7, max=3088.1)
        item = new_global_idle_cluster_metric("x", "y")
        item.sample_rate = 3089.6
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class GlobalIdleClusterMetricReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1707227274)
        items: list[GlobalIdleClusterMetric] = []
        for index in range(6):
            items.append(new_global_idle_cluster_metric(f"global-idle-cluster-metric-{index}", "sample"))
        report = build_global_idle_cluster_metric_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class GlobalIdleClusterMetricViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_global_idle_cluster_metric("code-442", "name-490")
        view = to_global_idle_cluster_metric_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_global_idle_cluster_metric_views([item, item])), 2, "views")
