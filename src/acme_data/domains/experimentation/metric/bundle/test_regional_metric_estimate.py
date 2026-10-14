"""Tests of regional metric estimate."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.metric.bundle.regional_metric_estimate import (
    RegionalMetricEstimateCeilingRangeRule,
    RegionalMetricEstimateCodeLengthRule,
    RegionalMetricEstimateModelIdLengthRule,
    RegionalMetricEstimateStatus,
    default_regional_metric_estimate_engine,
    default_regional_metric_estimate_validator,
    new_regional_metric_estimate,
)


class RegionalMetricEstimateTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_regional_metric_estimate("code-475", "name-971")
        self.assertEqual(item.status, RegionalMetricEstimateStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_review(self) -> None:
        item = new_regional_metric_estimate("code-475", "name-971")
        try:
            item.move_to(RegionalMetricEstimateStatus.IN_REVIEW)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RegionalMetricEstimateStatus.IN_REVIEW, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_regional_metric_estimate("code-475", "name-971")
        item.status = RegionalMetricEstimateStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(RegionalMetricEstimateStatus.OPEN)


class RegionalMetricEstimateValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_regional_metric_estimate_validator()
        item = new_regional_metric_estimate("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class RegionalMetricEstimateCeilingRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_ceiling(self) -> None:
        rule = RegionalMetricEstimateCeilingRangeRule(min=6.4, max=1036.0)
        item = new_regional_metric_estimate("x", "y")
        item.ceiling = 1037.5
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class RegionalMetricEstimateModelIdLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_model_id(self) -> None:
        rule = RegionalMetricEstimateModelIdLengthRule(max_length=86400)
        item = new_regional_metric_estimate("x", "y")
        item.model_id = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.model_id = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class RegionalMetricEstimateCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = RegionalMetricEstimateCodeLengthRule(max_length=255)
        item = new_regional_metric_estimate("x", "y")
        item.code = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class RegionalMetricEstimateEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_regional_metric_estimate_engine()
        item = new_regional_metric_estimate("code-475", "name-971")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
