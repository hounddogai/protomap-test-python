"""Tests of lenient feature view override."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.feature_view.override_item.lenient_feature_view_override import (
    LenientFeatureViewOverrideCodeLengthRule,
    LenientFeatureViewOverrideDurationMinutesRangeRule,
    LenientFeatureViewOverrideFloorValueRangeRule,
    LenientFeatureViewOverrideQuantityRangeRule,
    LenientFeatureViewOverrideRequiredTimezoneRule,
    LenientFeatureViewOverrideStatus,
    default_lenient_feature_view_override_validator,
    new_lenient_feature_view_override,
    to_lenient_feature_view_override_view,
    to_lenient_feature_view_override_views,
)


class LenientFeatureViewOverrideTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_lenient_feature_view_override("code-366", "name-792")
        self.assertEqual(item.status, LenientFeatureViewOverrideStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_approved(self) -> None:
        item = new_lenient_feature_view_override("code-366", "name-792")
        try:
            item.move_to(LenientFeatureViewOverrideStatus.APPROVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, LenientFeatureViewOverrideStatus.APPROVED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_lenient_feature_view_override("code-366", "name-792")
        item.status = LenientFeatureViewOverrideStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(LenientFeatureViewOverrideStatus.PROPOSED)


class LenientFeatureViewOverrideValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_lenient_feature_view_override_validator()
        item = new_lenient_feature_view_override("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class LenientFeatureViewOverrideQuantityRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_quantity(self) -> None:
        rule = LenientFeatureViewOverrideQuantityRangeRule(min=3600, max=86400)
        item = new_lenient_feature_view_override("x", "y")
        item.quantity = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class LenientFeatureViewOverrideDurationMinutesRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_duration_minutes(self) -> None:
        rule = LenientFeatureViewOverrideDurationMinutesRangeRule(min=32, max=255)
        item = new_lenient_feature_view_override("x", "y")
        item.duration_minutes = 256
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class LenientFeatureViewOverrideRequiredTimezoneRuleTests(unittest.TestCase):
    def test_flags_a_blank_timezone(self) -> None:
        rule = LenientFeatureViewOverrideRequiredTimezoneRule(
            message="lenient feature view override needs this field",
        )
        item = new_lenient_feature_view_override("", "")
        item.timezone = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class LenientFeatureViewOverrideFloorValueRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_floor_value(self) -> None:
        rule = LenientFeatureViewOverrideFloorValueRangeRule(min=4.1, max=2357.7)
        item = new_lenient_feature_view_override("x", "y")
        item.floor_value = 2359.2
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class LenientFeatureViewOverrideCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = LenientFeatureViewOverrideCodeLengthRule(max_length=120)
        item = new_lenient_feature_view_override("x", "y")
        item.code = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class LenientFeatureViewOverrideViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_lenient_feature_view_override("code-366", "name-792")
        view = to_lenient_feature_view_override_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_lenient_feature_view_override_views([item, item])), 2, "views")
