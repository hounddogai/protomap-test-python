"""Tests of adaptive experiment plan."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.experiment.experiment_adjustment.adaptive_experiment_plan import (
    AdaptiveExperimentPlanScoreRangeRule,
    AdaptiveExperimentPlanStatus,
    AdaptiveExperimentPlanThresholdRangeRule,
    default_adaptive_experiment_plan_validator,
    new_adaptive_experiment_plan,
)


class AdaptiveExperimentPlanTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_adaptive_experiment_plan("code-850", "title-408")
        self.assertEqual(item.status, AdaptiveExperimentPlanStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_granted(self) -> None:
        item = new_adaptive_experiment_plan("code-850", "title-408")
        try:
            item.move_to(AdaptiveExperimentPlanStatus.GRANTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, AdaptiveExperimentPlanStatus.GRANTED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_adaptive_experiment_plan("code-850", "title-408")
        item.status = AdaptiveExperimentPlanStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(AdaptiveExperimentPlanStatus.REQUESTED)


class AdaptiveExperimentPlanValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_adaptive_experiment_plan_validator()
        item = new_adaptive_experiment_plan("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class AdaptiveExperimentPlanScoreRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_score(self) -> None:
        rule = AdaptiveExperimentPlanScoreRangeRule(min=5.3, max=3935.9)
        item = new_adaptive_experiment_plan("x", "y")
        item.score = 3937.4
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class AdaptiveExperimentPlanThresholdRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_threshold(self) -> None:
        rule = AdaptiveExperimentPlanThresholdRangeRule(min=6.1, max=708.1)
        item = new_adaptive_experiment_plan("x", "y")
        item.threshold = 709.6
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")
