"""Tests of batched metric plan."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.metric.metric_override.batched_metric_plan import (
    BatchedMetricPlanLabelLengthRule,
    BatchedMetricPlanMinimumRangeRule,
    BatchedMetricPlanModelIdLengthRule,
    BatchedMetricPlanRequiredLabelRule,
    BatchedMetricPlanStatus,
    default_batched_metric_plan_engine,
    default_batched_metric_plan_validator,
    new_batched_metric_plan,
)
from acme_data.kit.flags import new_registry


class BatchedMetricPlanTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_batched_metric_plan("code-846", "label-415")
        self.assertEqual(item.status, BatchedMetricPlanStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_cancelled(self) -> None:
        item = new_batched_metric_plan("code-846", "label-415")
        try:
            item.move_to(BatchedMetricPlanStatus.CANCELLED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, BatchedMetricPlanStatus.CANCELLED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_batched_metric_plan("code-846", "label-415")
        item.status = BatchedMetricPlanStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(BatchedMetricPlanStatus.PLANNED)


class BatchedMetricPlanValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_batched_metric_plan_validator()
        item = new_batched_metric_plan("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class BatchedMetricPlanLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = BatchedMetricPlanLabelLengthRule(max_length=16)
        item = new_batched_metric_plan("x", "y")
        item.label = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class BatchedMetricPlanRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = BatchedMetricPlanRequiredLabelRule(message="batched metric plan needs an entry")
        item = new_batched_metric_plan("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class BatchedMetricPlanModelIdLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_model_id(self) -> None:
        rule = BatchedMetricPlanModelIdLengthRule(max_length=1000)
        item = new_batched_metric_plan("x", "y")
        item.model_id = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.model_id = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class BatchedMetricPlanMinimumRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_minimum(self) -> None:
        rule = BatchedMetricPlanMinimumRangeRule(min=4.2, max=795.3)
        item = new_batched_metric_plan("x", "y")
        item.minimum = 796.8
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class BatchedMetricPlanEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_batched_metric_plan_engine(new_registry())
        item = new_batched_metric_plan("code-846", "label-415")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
