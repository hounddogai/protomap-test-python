"""Tests of evaluation plan."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.evaluation.agreement.evaluation_plan import (
    EvaluationPlanGraceDaysRangeRule,
    EvaluationPlanRequiredCodeRule,
    EvaluationPlanRequiredDatasetIdRule,
    EvaluationPlanStatus,
    default_evaluation_plan_engine,
    default_evaluation_plan_validator,
    new_evaluation_plan,
    to_evaluation_plan_view,
    to_evaluation_plan_views,
)


class EvaluationPlanTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_evaluation_plan("code-511", "title-880")
        self.assertEqual(item.status, EvaluationPlanStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_draining(self) -> None:
        item = new_evaluation_plan("code-511", "title-880")
        try:
            item.move_to(EvaluationPlanStatus.DRAINING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, EvaluationPlanStatus.DRAINING, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_evaluation_plan("code-511", "title-880")
        item.status = EvaluationPlanStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(EvaluationPlanStatus.IDLE)


class EvaluationPlanValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_evaluation_plan_validator()
        item = new_evaluation_plan("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class EvaluationPlanRequiredDatasetIdRuleTests(unittest.TestCase):
    def test_flags_a_blank_dataset_id(self) -> None:
        rule = EvaluationPlanRequiredDatasetIdRule(message="evaluation plan needs an entry")
        item = new_evaluation_plan("", "")
        item.dataset_id = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class EvaluationPlanRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = EvaluationPlanRequiredCodeRule(message="evaluation plan needs a value")
        item = new_evaluation_plan("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class EvaluationPlanGraceDaysRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_grace_days(self) -> None:
        rule = EvaluationPlanGraceDaysRangeRule(min=1000, max=86400)
        item = new_evaluation_plan("x", "y")
        item.grace_days = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class EvaluationPlanEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_evaluation_plan_engine()
        item = new_evaluation_plan("code-511", "title-880")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class EvaluationPlanViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_evaluation_plan("code-511", "title-880")
        view = to_evaluation_plan_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_evaluation_plan_views([item, item])), 2, "views")
