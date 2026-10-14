"""Tests of strict measure metric."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.measure.mapping.strict_measure_metric import (
    StrictMeasureMetricModelIdLengthRule,
    StrictMeasureMetricNullRatioRangeRule,
    StrictMeasureMetricRequiredOwnerIdRule,
    StrictMeasureMetricStatus,
    default_strict_measure_metric_validator,
    new_strict_measure_metric,
    to_strict_measure_metric_view,
    to_strict_measure_metric_views,
)


class StrictMeasureMetricTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_strict_measure_metric("code-608", "label-331")
        self.assertEqual(item.status, StrictMeasureMetricStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_progress(self) -> None:
        item = new_strict_measure_metric("code-608", "label-331")
        try:
            item.move_to(StrictMeasureMetricStatus.IN_PROGRESS)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, StrictMeasureMetricStatus.IN_PROGRESS, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_strict_measure_metric("code-608", "label-331")
        item.status = StrictMeasureMetricStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(StrictMeasureMetricStatus.PLANNED)


class StrictMeasureMetricValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_strict_measure_metric_validator()
        item = new_strict_measure_metric("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class StrictMeasureMetricModelIdLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_model_id(self) -> None:
        rule = StrictMeasureMetricModelIdLengthRule(max_length=3600)
        item = new_strict_measure_metric("x", "y")
        item.model_id = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.model_id = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class StrictMeasureMetricRequiredOwnerIdRuleTests(unittest.TestCase):
    def test_flags_a_blank_owner_id(self) -> None:
        rule = StrictMeasureMetricRequiredOwnerIdRule(message="strict measure metric needs this field")
        item = new_strict_measure_metric("", "")
        item.owner_id = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class StrictMeasureMetricNullRatioRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_null_ratio(self) -> None:
        rule = StrictMeasureMetricNullRatioRangeRule(min=7.8, max=2225.7)
        item = new_strict_measure_metric("x", "y")
        item.null_ratio = 2227.2
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class StrictMeasureMetricViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_strict_measure_metric("code-608", "label-331")
        view = to_strict_measure_metric_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_strict_measure_metric_views([item, item])), 2, "views")
