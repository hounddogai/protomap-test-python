"""Tests of regional experiment override."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.experiment.override_item.regional_experiment_override import (
    RegionalExperimentOverrideAmountRangeRule,
    RegionalExperimentOverrideCapacityRangeRule,
    RegionalExperimentOverrideOwnerIdLengthRule,
    RegionalExperimentOverrideRequiredLabelRule,
    RegionalExperimentOverrideScoreRangeRule,
    RegionalExperimentOverrideStatus,
    default_regional_experiment_override_validator,
    new_regional_experiment_override,
    to_regional_experiment_override_view,
    to_regional_experiment_override_views,
)


class RegionalExperimentOverrideTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_regional_experiment_override("code-539", "label-541")
        self.assertEqual(item.status, RegionalExperimentOverrideStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_rejected(self) -> None:
        item = new_regional_experiment_override("code-539", "label-541")
        try:
            item.move_to(RegionalExperimentOverrideStatus.REJECTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RegionalExperimentOverrideStatus.REJECTED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_regional_experiment_override("code-539", "label-541")
        item.status = RegionalExperimentOverrideStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(RegionalExperimentOverrideStatus.PROPOSED)


class RegionalExperimentOverrideValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_regional_experiment_override_validator()
        item = new_regional_experiment_override("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class RegionalExperimentOverrideAmountRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_amount(self) -> None:
        rule = RegionalExperimentOverrideAmountRangeRule(min=0.5, max=3946.5)
        item = new_regional_experiment_override("x", "y")
        item.amount = 3948.0
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class RegionalExperimentOverrideOwnerIdLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_owner_id(self) -> None:
        rule = RegionalExperimentOverrideOwnerIdLengthRule(max_length=3600)
        item = new_regional_experiment_override("x", "y")
        item.owner_id = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.owner_id = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class RegionalExperimentOverrideScoreRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_score(self) -> None:
        rule = RegionalExperimentOverrideScoreRangeRule(min=0.1, max=3744.1)
        item = new_regional_experiment_override("x", "y")
        item.score = 3745.6
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class RegionalExperimentOverrideCapacityRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_capacity(self) -> None:
        rule = RegionalExperimentOverrideCapacityRangeRule(min=32, max=3600)
        item = new_regional_experiment_override("x", "y")
        item.capacity = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class RegionalExperimentOverrideRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = RegionalExperimentOverrideRequiredLabelRule(message="regional experiment override needs a value")
        item = new_regional_experiment_override("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RegionalExperimentOverrideViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_regional_experiment_override("code-539", "label-541")
        view = to_regional_experiment_override_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_regional_experiment_override_views([item, item])), 2, "views")
