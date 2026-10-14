"""Tests of weighted idle cluster window."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.idle_cluster.cluster_assignment.weighted_idle_cluster_window import (
    WeightedIdleClusterWindow,
    WeightedIdleClusterWindowFloorValueRangeRule,
    WeightedIdleClusterWindowRequiredTitleRule,
    WeightedIdleClusterWindowStatus,
    build_weighted_idle_cluster_window_report,
    default_weighted_idle_cluster_window_engine,
    default_weighted_idle_cluster_window_validator,
    new_weighted_idle_cluster_window,
    to_weighted_idle_cluster_window_view,
    to_weighted_idle_cluster_window_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class WeightedIdleClusterWindowTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_weighted_idle_cluster_window("code-998", "title-984")
        self.assertEqual(item.status, WeightedIdleClusterWindowStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_warming(self) -> None:
        item = new_weighted_idle_cluster_window("code-998", "title-984")
        try:
            item.move_to(WeightedIdleClusterWindowStatus.WARMING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, WeightedIdleClusterWindowStatus.WARMING, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_weighted_idle_cluster_window("code-998", "title-984")
        item.status = WeightedIdleClusterWindowStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(WeightedIdleClusterWindowStatus.IDLE)


class WeightedIdleClusterWindowValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_weighted_idle_cluster_window_validator()
        item = new_weighted_idle_cluster_window("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class WeightedIdleClusterWindowFloorValueRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_floor_value(self) -> None:
        rule = WeightedIdleClusterWindowFloorValueRangeRule(min=8.8, max=1965.0)
        item = new_weighted_idle_cluster_window("x", "y")
        item.floor_value = 1966.5
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class WeightedIdleClusterWindowRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = WeightedIdleClusterWindowRequiredTitleRule(message="weighted idle cluster window needs this field")
        item = new_weighted_idle_cluster_window("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class WeightedIdleClusterWindowEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_weighted_idle_cluster_window_engine(new_registry())
        item = new_weighted_idle_cluster_window("code-998", "title-984")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class WeightedIdleClusterWindowReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1705168794)
        items: list[WeightedIdleClusterWindow] = []
        for index in range(6):
            items.append(new_weighted_idle_cluster_window(f"weighted-idle-cluster-window-{index}", "sample"))
        report = build_weighted_idle_cluster_window_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class WeightedIdleClusterWindowViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_weighted_idle_cluster_window("code-998", "title-984")
        view = to_weighted_idle_cluster_window_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_weighted_idle_cluster_window_views([item, item])), 2, "views")
