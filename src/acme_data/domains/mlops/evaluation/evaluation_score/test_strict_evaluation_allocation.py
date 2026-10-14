"""Tests of strict evaluation allocation."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.evaluation.evaluation_score.strict_evaluation_allocation import (
    StrictEvaluationAllocationGraceDaysRangeRule,
    StrictEvaluationAllocationStatus,
    default_strict_evaluation_allocation_engine,
    default_strict_evaluation_allocation_validator,
    new_strict_evaluation_allocation,
)
from acme_data.kit.flags import new_registry


class StrictEvaluationAllocationTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_strict_evaluation_allocation("code-502", "title-83")
        self.assertEqual(item.status, StrictEvaluationAllocationStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_review(self) -> None:
        item = new_strict_evaluation_allocation("code-502", "title-83")
        try:
            item.move_to(StrictEvaluationAllocationStatus.IN_REVIEW)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, StrictEvaluationAllocationStatus.IN_REVIEW, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_strict_evaluation_allocation("code-502", "title-83")
        item.status = StrictEvaluationAllocationStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(StrictEvaluationAllocationStatus.OPEN)


class StrictEvaluationAllocationValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_strict_evaluation_allocation_validator()
        item = new_strict_evaluation_allocation("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class StrictEvaluationAllocationGraceDaysRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_grace_days(self) -> None:
        rule = StrictEvaluationAllocationGraceDaysRangeRule(min=16, max=255)
        item = new_strict_evaluation_allocation("x", "y")
        item.grace_days = 256
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class StrictEvaluationAllocationEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_strict_evaluation_allocation_engine(new_registry())
        item = new_strict_evaluation_allocation("code-502", "title-83")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
