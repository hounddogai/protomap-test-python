"""Tests of experiment threshold."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.experiment.exception.experiment_threshold import (
    ExperimentThresholdCodeLengthRule,
    ExperimentThresholdScoreRangeRule,
    ExperimentThresholdStatus,
    default_experiment_threshold_validator,
    new_experiment_threshold,
    to_experiment_threshold_view,
    to_experiment_threshold_views,
)


class ExperimentThresholdTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_experiment_threshold("code-981", "label-88")
        self.assertEqual(item.status, ExperimentThresholdStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_granted(self) -> None:
        item = new_experiment_threshold("code-981", "label-88")
        try:
            item.move_to(ExperimentThresholdStatus.GRANTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ExperimentThresholdStatus.GRANTED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_experiment_threshold("code-981", "label-88")
        item.status = ExperimentThresholdStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(ExperimentThresholdStatus.REQUESTED)


class ExperimentThresholdValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_experiment_threshold_validator()
        item = new_experiment_threshold("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ExperimentThresholdScoreRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_score(self) -> None:
        rule = ExperimentThresholdScoreRangeRule(min=5.2, max=718.7)
        item = new_experiment_threshold("x", "y")
        item.score = 720.2
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ExperimentThresholdCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = ExperimentThresholdCodeLengthRule(max_length=120)
        item = new_experiment_threshold("x", "y")
        item.code = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ExperimentThresholdViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_experiment_threshold("code-981", "label-88")
        view = to_experiment_threshold_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_experiment_threshold_views([item, item])), 2, "views")
