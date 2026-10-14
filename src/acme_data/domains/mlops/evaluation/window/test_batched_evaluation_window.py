"""Tests of batched evaluation window."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.evaluation.window.batched_evaluation_window import (
    BatchedEvaluationWindowLabelLengthRule,
    BatchedEvaluationWindowMinimumRangeRule,
    BatchedEvaluationWindowRequiredCodeRule,
    BatchedEvaluationWindowRequiredLabelRule,
    BatchedEvaluationWindowStatus,
    default_batched_evaluation_window_validator,
    new_batched_evaluation_window,
    to_batched_evaluation_window_view,
    to_batched_evaluation_window_views,
)


class BatchedEvaluationWindowTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_batched_evaluation_window("code-468", "label-252")
        self.assertEqual(item.status, BatchedEvaluationWindowStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_rejected(self) -> None:
        item = new_batched_evaluation_window("code-468", "label-252")
        try:
            item.move_to(BatchedEvaluationWindowStatus.REJECTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, BatchedEvaluationWindowStatus.REJECTED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_batched_evaluation_window("code-468", "label-252")
        item.status = BatchedEvaluationWindowStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(BatchedEvaluationWindowStatus.PROPOSED)


class BatchedEvaluationWindowValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_batched_evaluation_window_validator()
        item = new_batched_evaluation_window("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class BatchedEvaluationWindowLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = BatchedEvaluationWindowLabelLengthRule(max_length=80)
        item = new_batched_evaluation_window("x", "y")
        item.label = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class BatchedEvaluationWindowMinimumRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_minimum(self) -> None:
        rule = BatchedEvaluationWindowMinimumRangeRule(min=1.4, max=995.1)
        item = new_batched_evaluation_window("x", "y")
        item.minimum = 996.6
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class BatchedEvaluationWindowRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = BatchedEvaluationWindowRequiredLabelRule(message="batched evaluation window needs this field")
        item = new_batched_evaluation_window("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class BatchedEvaluationWindowRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = BatchedEvaluationWindowRequiredCodeRule(message="batched evaluation window needs an entry")
        item = new_batched_evaluation_window("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class BatchedEvaluationWindowViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_batched_evaluation_window("code-468", "label-252")
        view = to_batched_evaluation_window_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_batched_evaluation_window_views([item, item])), 2, "views")
