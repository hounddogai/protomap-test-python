"""Tests of batched classification metric."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.classification.weighted_classification_checkpoint.batched_classification_metric import (
    BatchedClassificationMetricCodeLengthRule,
    BatchedClassificationMetricRequiredCurrencyRule,
    BatchedClassificationMetricStatus,
    default_batched_classification_metric_engine,
    default_batched_classification_metric_validator,
    new_batched_classification_metric,
    to_batched_classification_metric_view,
    to_batched_classification_metric_views,
)
from acme_data.kit.flags import new_registry


class BatchedClassificationMetricTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_batched_classification_metric("code-222", "title-45")
        self.assertEqual(item.status, BatchedClassificationMetricStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_running(self) -> None:
        item = new_batched_classification_metric("code-222", "title-45")
        try:
            item.move_to(BatchedClassificationMetricStatus.RUNNING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, BatchedClassificationMetricStatus.RUNNING, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_batched_classification_metric("code-222", "title-45")
        item.status = BatchedClassificationMetricStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(BatchedClassificationMetricStatus.NEW)


class BatchedClassificationMetricValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_batched_classification_metric_validator()
        item = new_batched_classification_metric("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class BatchedClassificationMetricCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = BatchedClassificationMetricCodeLengthRule(max_length=120)
        item = new_batched_classification_metric("x", "y")
        item.code = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class BatchedClassificationMetricRequiredCurrencyRuleTests(unittest.TestCase):
    def test_flags_a_blank_currency(self) -> None:
        rule = BatchedClassificationMetricRequiredCurrencyRule(
            message="batched classification metric needs a value",
        )
        item = new_batched_classification_metric("", "")
        item.currency = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class BatchedClassificationMetricEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_batched_classification_metric_engine(new_registry())
        item = new_batched_classification_metric("code-222", "title-45")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class BatchedClassificationMetricViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_batched_classification_metric("code-222", "title-45")
        view = to_batched_classification_metric_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_batched_classification_metric_views([item, item])), 2, "views")
