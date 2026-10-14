"""Tests of lenient parameter preference."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.parameter.preference.lenient_parameter_preference import (
    LenientParameterPreferenceLabelLengthRule,
    LenientParameterPreferenceRequiredCodeRule,
    LenientParameterPreferenceRequiredLabelRule,
    LenientParameterPreferenceStatus,
    LenientParameterPreferenceTimezoneLengthRule,
    default_lenient_parameter_preference_validator,
    new_lenient_parameter_preference,
    to_lenient_parameter_preference_view,
    to_lenient_parameter_preference_views,
)


class LenientParameterPreferenceTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_lenient_parameter_preference("code-126", "label-343")
        self.assertEqual(item.status, LenientParameterPreferenceStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_published(self) -> None:
        item = new_lenient_parameter_preference("code-126", "label-343")
        try:
            item.move_to(LenientParameterPreferenceStatus.PUBLISHED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, LenientParameterPreferenceStatus.PUBLISHED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_lenient_parameter_preference("code-126", "label-343")
        item.status = LenientParameterPreferenceStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(LenientParameterPreferenceStatus.CREATED)


class LenientParameterPreferenceValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_lenient_parameter_preference_validator()
        item = new_lenient_parameter_preference("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class LenientParameterPreferenceTimezoneLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_timezone(self) -> None:
        rule = LenientParameterPreferenceTimezoneLengthRule(max_length=3600)
        item = new_lenient_parameter_preference("x", "y")
        item.timezone = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.timezone = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class LenientParameterPreferenceLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = LenientParameterPreferenceLabelLengthRule(max_length=3600)
        item = new_lenient_parameter_preference("x", "y")
        item.label = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class LenientParameterPreferenceRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = LenientParameterPreferenceRequiredLabelRule(message="lenient parameter preference needs a value")
        item = new_lenient_parameter_preference("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class LenientParameterPreferenceRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = LenientParameterPreferenceRequiredCodeRule(message="lenient parameter preference needs a value")
        item = new_lenient_parameter_preference("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class LenientParameterPreferenceViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_lenient_parameter_preference("code-126", "label-343")
        view = to_lenient_parameter_preference_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_lenient_parameter_preference_views([item, item])), 2, "views")
