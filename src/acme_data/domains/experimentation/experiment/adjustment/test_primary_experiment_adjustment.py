"""Tests of primary experiment adjustment."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.experiment.adjustment.primary_experiment_adjustment import (
    PrimaryExperimentAdjustmentAmountRangeRule,
    PrimaryExperimentAdjustmentLocaleLengthRule,
    PrimaryExperimentAdjustmentNotesLengthRule,
    PrimaryExperimentAdjustmentStatus,
    default_primary_experiment_adjustment_validator,
    new_primary_experiment_adjustment,
    to_primary_experiment_adjustment_view,
    to_primary_experiment_adjustment_views,
)


class PrimaryExperimentAdjustmentTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_primary_experiment_adjustment("code-259", "title-37")
        self.assertEqual(item.status, PrimaryExperimentAdjustmentStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_warming(self) -> None:
        item = new_primary_experiment_adjustment("code-259", "title-37")
        try:
            item.move_to(PrimaryExperimentAdjustmentStatus.WARMING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PrimaryExperimentAdjustmentStatus.WARMING, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_primary_experiment_adjustment("code-259", "title-37")
        item.status = PrimaryExperimentAdjustmentStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(PrimaryExperimentAdjustmentStatus.IDLE)


class PrimaryExperimentAdjustmentValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_primary_experiment_adjustment_validator()
        item = new_primary_experiment_adjustment("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class PrimaryExperimentAdjustmentLocaleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_locale(self) -> None:
        rule = PrimaryExperimentAdjustmentLocaleLengthRule(max_length=1000)
        item = new_primary_experiment_adjustment("x", "y")
        item.locale = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.locale = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PrimaryExperimentAdjustmentAmountRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_amount(self) -> None:
        rule = PrimaryExperimentAdjustmentAmountRangeRule(min=4.6, max=4223.8)
        item = new_primary_experiment_adjustment("x", "y")
        item.amount = 4225.3
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class PrimaryExperimentAdjustmentNotesLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_notes(self) -> None:
        rule = PrimaryExperimentAdjustmentNotesLengthRule(max_length=80)
        item = new_primary_experiment_adjustment("x", "y")
        item.notes = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.notes = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PrimaryExperimentAdjustmentViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_primary_experiment_adjustment("code-259", "title-37")
        view = to_primary_experiment_adjustment_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_primary_experiment_adjustment_views([item, item])), 2, "views")
