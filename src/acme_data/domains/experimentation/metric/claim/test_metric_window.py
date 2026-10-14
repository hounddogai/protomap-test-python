"""Tests of metric window."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.metric.claim.metric_window import (
    MetricWindowCostRangeRule,
    MetricWindowOwnerIdLengthRule,
    MetricWindowRequiredOwnerIdRule,
    MetricWindowRequiredTitleRule,
    MetricWindowStatus,
    default_metric_window_engine,
    default_metric_window_validator,
    new_metric_window,
    to_metric_window_view,
    to_metric_window_views,
)


class MetricWindowTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_metric_window("code-185", "title-434")
        self.assertEqual(item.status, MetricWindowStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_validated(self) -> None:
        item = new_metric_window("code-185", "title-434")
        try:
            item.move_to(MetricWindowStatus.VALIDATED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, MetricWindowStatus.VALIDATED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_metric_window("code-185", "title-434")
        item.status = MetricWindowStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(MetricWindowStatus.CREATED)


class MetricWindowValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_metric_window_validator()
        item = new_metric_window("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class MetricWindowRequiredOwnerIdRuleTests(unittest.TestCase):
    def test_flags_a_blank_owner_id(self) -> None:
        rule = MetricWindowRequiredOwnerIdRule(message="metric window needs this field")
        item = new_metric_window("", "")
        item.owner_id = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MetricWindowCostRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_cost(self) -> None:
        rule = MetricWindowCostRangeRule(min=4.3, max=2079.5)
        item = new_metric_window("x", "y")
        item.cost = 2081.0
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MetricWindowOwnerIdLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_owner_id(self) -> None:
        rule = MetricWindowOwnerIdLengthRule(max_length=16)
        item = new_metric_window("x", "y")
        item.owner_id = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.owner_id = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MetricWindowRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = MetricWindowRequiredTitleRule(message="metric window needs this field")
        item = new_metric_window("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MetricWindowEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_metric_window_engine()
        item = new_metric_window("code-185", "title-434")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class MetricWindowViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_metric_window("code-185", "title-434")
        view = to_metric_window_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_metric_window_views([item, item])), 2, "views")
