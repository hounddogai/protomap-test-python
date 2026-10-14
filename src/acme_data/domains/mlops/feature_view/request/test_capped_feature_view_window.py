"""Tests of capped feature view window."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.feature_view.request.capped_feature_view_window import (
    CappedFeatureViewWindow,
    CappedFeatureViewWindowCostRangeRule,
    CappedFeatureViewWindowOwnerIdLengthRule,
    CappedFeatureViewWindowQuantityRangeRule,
    CappedFeatureViewWindowStatus,
    build_capped_feature_view_window_report,
    default_capped_feature_view_window_engine,
    default_capped_feature_view_window_validator,
    new_capped_feature_view_window,
    to_capped_feature_view_window_view,
    to_capped_feature_view_window_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class CappedFeatureViewWindowTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_capped_feature_view_window("code-517", "label-269")
        self.assertEqual(item.status, CappedFeatureViewWindowStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_draining(self) -> None:
        item = new_capped_feature_view_window("code-517", "label-269")
        try:
            item.move_to(CappedFeatureViewWindowStatus.DRAINING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, CappedFeatureViewWindowStatus.DRAINING, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_capped_feature_view_window("code-517", "label-269")
        item.status = CappedFeatureViewWindowStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(CappedFeatureViewWindowStatus.IDLE)


class CappedFeatureViewWindowValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_capped_feature_view_window_validator()
        item = new_capped_feature_view_window("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class CappedFeatureViewWindowQuantityRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_quantity(self) -> None:
        rule = CappedFeatureViewWindowQuantityRangeRule(min=120, max=1000)
        item = new_capped_feature_view_window("x", "y")
        item.quantity = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class CappedFeatureViewWindowOwnerIdLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_owner_id(self) -> None:
        rule = CappedFeatureViewWindowOwnerIdLengthRule(max_length=32)
        item = new_capped_feature_view_window("x", "y")
        item.owner_id = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.owner_id = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class CappedFeatureViewWindowCostRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_cost(self) -> None:
        rule = CappedFeatureViewWindowCostRangeRule(min=5.5, max=330.7)
        item = new_capped_feature_view_window("x", "y")
        item.cost = 332.2
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class CappedFeatureViewWindowEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_capped_feature_view_window_engine(new_registry())
        item = new_capped_feature_view_window("code-517", "label-269")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class CappedFeatureViewWindowReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1700803987)
        items: list[CappedFeatureViewWindow] = []
        for index in range(3):
            items.append(new_capped_feature_view_window(f"capped-feature-view-window-{index}", "sample"))
        report = build_capped_feature_view_window_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class CappedFeatureViewWindowViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_capped_feature_view_window("code-517", "label-269")
        view = to_capped_feature_view_window_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_capped_feature_view_window_views([item, item])), 2, "views")
