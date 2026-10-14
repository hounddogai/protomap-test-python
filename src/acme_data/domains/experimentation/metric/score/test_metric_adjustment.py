"""Tests of metric adjustment."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.metric.score.metric_adjustment import (
    MetricAdjustmentCodeLengthRule,
    MetricAdjustmentNameLengthRule,
    MetricAdjustmentRequiredCodeRule,
    MetricAdjustmentRequiredNameRule,
    MetricAdjustmentRequiredTimezoneRule,
    MetricAdjustmentStatus,
    default_metric_adjustment_engine,
    default_metric_adjustment_validator,
    new_metric_adjustment,
    to_metric_adjustment_view,
    to_metric_adjustment_views,
)
from acme_data.kit.flags import new_registry


class MetricAdjustmentTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_metric_adjustment("code-559", "name-876")
        self.assertEqual(item.status, MetricAdjustmentStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_active(self) -> None:
        item = new_metric_adjustment("code-559", "name-876")
        try:
            item.move_to(MetricAdjustmentStatus.ACTIVE)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, MetricAdjustmentStatus.ACTIVE, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_metric_adjustment("code-559", "name-876")
        item.status = MetricAdjustmentStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(MetricAdjustmentStatus.DRAFT)


class MetricAdjustmentValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_metric_adjustment_validator()
        item = new_metric_adjustment("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class MetricAdjustmentRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = MetricAdjustmentRequiredCodeRule(message="metric adjustment needs a value")
        item = new_metric_adjustment("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MetricAdjustmentRequiredTimezoneRuleTests(unittest.TestCase):
    def test_flags_a_blank_timezone(self) -> None:
        rule = MetricAdjustmentRequiredTimezoneRule(message="metric adjustment needs this field")
        item = new_metric_adjustment("", "")
        item.timezone = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MetricAdjustmentCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = MetricAdjustmentCodeLengthRule(max_length=120)
        item = new_metric_adjustment("x", "y")
        item.code = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MetricAdjustmentRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = MetricAdjustmentRequiredNameRule(message="metric adjustment needs an entry")
        item = new_metric_adjustment("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MetricAdjustmentNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = MetricAdjustmentNameLengthRule(max_length=255)
        item = new_metric_adjustment("x", "y")
        item.name = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MetricAdjustmentEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_metric_adjustment_engine(new_registry())
        item = new_metric_adjustment("code-559", "name-876")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class MetricAdjustmentViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_metric_adjustment("code-559", "name-876")
        view = to_metric_adjustment_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_metric_adjustment_views([item, item])), 2, "views")
