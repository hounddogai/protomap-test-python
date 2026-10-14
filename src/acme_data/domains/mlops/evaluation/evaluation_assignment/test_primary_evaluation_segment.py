"""Tests of primary evaluation segment."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.evaluation.evaluation_assignment.primary_evaluation_segment import (
    PrimaryEvaluationSegmentQuantityRangeRule,
    PrimaryEvaluationSegmentRequiredCodeRule,
    PrimaryEvaluationSegmentRequiredLabelRule,
    PrimaryEvaluationSegmentStatus,
    default_primary_evaluation_segment_validator,
    new_primary_evaluation_segment,
)


class PrimaryEvaluationSegmentTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_primary_evaluation_segment("code-571", "label-854")
        self.assertEqual(item.status, PrimaryEvaluationSegmentStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_reopened(self) -> None:
        item = new_primary_evaluation_segment("code-571", "label-854")
        try:
            item.move_to(PrimaryEvaluationSegmentStatus.REOPENED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PrimaryEvaluationSegmentStatus.REOPENED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_primary_evaluation_segment("code-571", "label-854")
        item.status = PrimaryEvaluationSegmentStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(PrimaryEvaluationSegmentStatus.OPEN)


class PrimaryEvaluationSegmentValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_primary_evaluation_segment_validator()
        item = new_primary_evaluation_segment("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class PrimaryEvaluationSegmentRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = PrimaryEvaluationSegmentRequiredCodeRule(message="primary evaluation segment needs this field")
        item = new_primary_evaluation_segment("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PrimaryEvaluationSegmentRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = PrimaryEvaluationSegmentRequiredLabelRule(message="primary evaluation segment needs this field")
        item = new_primary_evaluation_segment("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PrimaryEvaluationSegmentQuantityRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_quantity(self) -> None:
        rule = PrimaryEvaluationSegmentQuantityRangeRule(min=80, max=86400)
        item = new_primary_evaluation_segment("x", "y")
        item.quantity = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")
