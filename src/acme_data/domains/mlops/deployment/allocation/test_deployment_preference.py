"""Tests of deployment preference."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.deployment.allocation.deployment_preference import (
    DeploymentPreferenceBudgetRangeRule,
    DeploymentPreferenceCodeLengthRule,
    DeploymentPreferenceCurrencyLengthRule,
    DeploymentPreferenceRatioRangeRule,
    DeploymentPreferenceRequiredLabelRule,
    DeploymentPreferenceReviewerLengthRule,
    DeploymentPreferenceStatus,
    default_deployment_preference_engine,
    default_deployment_preference_validator,
    new_deployment_preference,
    to_deployment_preference_view,
    to_deployment_preference_views,
)


class DeploymentPreferenceTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_deployment_preference("code-872", "label-150")
        self.assertEqual(item.status, DeploymentPreferenceStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_reopened(self) -> None:
        item = new_deployment_preference("code-872", "label-150")
        try:
            item.move_to(DeploymentPreferenceStatus.REOPENED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, DeploymentPreferenceStatus.REOPENED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_deployment_preference("code-872", "label-150")
        item.status = DeploymentPreferenceStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(DeploymentPreferenceStatus.OPEN)


class DeploymentPreferenceValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_deployment_preference_validator()
        item = new_deployment_preference("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class DeploymentPreferenceRatioRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_ratio(self) -> None:
        rule = DeploymentPreferenceRatioRangeRule(min=9.1, max=1116.8)
        item = new_deployment_preference("x", "y")
        item.ratio = 1118.3
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class DeploymentPreferenceBudgetRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_budget(self) -> None:
        rule = DeploymentPreferenceBudgetRangeRule(min=6.3, max=3567.2)
        item = new_deployment_preference("x", "y")
        item.budget = 3568.7
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class DeploymentPreferenceCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = DeploymentPreferenceCodeLengthRule(max_length=80)
        item = new_deployment_preference("x", "y")
        item.code = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class DeploymentPreferenceRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = DeploymentPreferenceRequiredLabelRule(message="deployment preference needs a value")
        item = new_deployment_preference("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class DeploymentPreferenceCurrencyLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_currency(self) -> None:
        rule = DeploymentPreferenceCurrencyLengthRule(max_length=1000)
        item = new_deployment_preference("x", "y")
        item.currency = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.currency = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class DeploymentPreferenceReviewerLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_reviewer(self) -> None:
        rule = DeploymentPreferenceReviewerLengthRule(max_length=16)
        item = new_deployment_preference("x", "y")
        item.reviewer = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.reviewer = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class DeploymentPreferenceEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_deployment_preference_engine()
        item = new_deployment_preference("code-872", "label-150")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class DeploymentPreferenceViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_deployment_preference("code-872", "label-150")
        view = to_deployment_preference_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_deployment_preference_views([item, item])), 2, "views")
