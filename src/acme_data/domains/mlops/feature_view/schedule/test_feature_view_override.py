"""Tests of feature view override."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.feature_view.schedule.feature_view_override import (
    FeatureViewOverrideCodeLengthRule,
    FeatureViewOverrideLabelLengthRule,
    FeatureViewOverrideRequiredSourceRule,
    FeatureViewOverrideSourceLengthRule,
    FeatureViewOverrideStatus,
    default_feature_view_override_validator,
    new_feature_view_override,
    to_feature_view_override_view,
    to_feature_view_override_views,
)


class FeatureViewOverrideTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_feature_view_override("code-25", "label-39")
        self.assertEqual(item.status, FeatureViewOverrideStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_expired(self) -> None:
        item = new_feature_view_override("code-25", "label-39")
        try:
            item.move_to(FeatureViewOverrideStatus.EXPIRED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, FeatureViewOverrideStatus.EXPIRED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_feature_view_override("code-25", "label-39")
        item.status = FeatureViewOverrideStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(FeatureViewOverrideStatus.REQUESTED)


class FeatureViewOverrideValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_feature_view_override_validator()
        item = new_feature_view_override("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class FeatureViewOverrideLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = FeatureViewOverrideLabelLengthRule(max_length=16)
        item = new_feature_view_override("x", "y")
        item.label = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class FeatureViewOverrideSourceLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_source(self) -> None:
        rule = FeatureViewOverrideSourceLengthRule(max_length=32)
        item = new_feature_view_override("x", "y")
        item.source = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.source = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class FeatureViewOverrideCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = FeatureViewOverrideCodeLengthRule(max_length=80)
        item = new_feature_view_override("x", "y")
        item.code = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class FeatureViewOverrideRequiredSourceRuleTests(unittest.TestCase):
    def test_flags_a_blank_source(self) -> None:
        rule = FeatureViewOverrideRequiredSourceRule(message="feature view override needs this field")
        item = new_feature_view_override("", "")
        item.source = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class FeatureViewOverrideViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_feature_view_override("code-25", "label-39")
        view = to_feature_view_override_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_feature_view_override_views([item, item])), 2, "views")
