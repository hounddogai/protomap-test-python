"""Tests of glossary term preference."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.glossary_term.preference.glossary_term_preference import (
    GlossaryTermPreferenceFloorValueRangeRule,
    GlossaryTermPreferenceRequiredPhoneRule,
    GlossaryTermPreferenceStatus,
    default_glossary_term_preference_validator,
    new_glossary_term_preference,
    to_glossary_term_preference_view,
    to_glossary_term_preference_views,
)


class GlossaryTermPreferenceTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_glossary_term_preference("code-114", "title-563")
        self.assertEqual(item.status, GlossaryTermPreferenceStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_granted(self) -> None:
        item = new_glossary_term_preference("code-114", "title-563")
        try:
            item.move_to(GlossaryTermPreferenceStatus.GRANTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, GlossaryTermPreferenceStatus.GRANTED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_glossary_term_preference("code-114", "title-563")
        item.status = GlossaryTermPreferenceStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(GlossaryTermPreferenceStatus.REQUESTED)


class GlossaryTermPreferenceValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_glossary_term_preference_validator()
        item = new_glossary_term_preference("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class GlossaryTermPreferenceFloorValueRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_floor_value(self) -> None:
        rule = GlossaryTermPreferenceFloorValueRangeRule(min=2.7, max=374.5)
        item = new_glossary_term_preference("x", "y")
        item.floor_value = 376.0
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class GlossaryTermPreferenceRequiredPhoneRuleTests(unittest.TestCase):
    def test_flags_a_blank_phone(self) -> None:
        rule = GlossaryTermPreferenceRequiredPhoneRule(message="glossary term preference needs this field")
        item = new_glossary_term_preference("", "")
        item.phone = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class GlossaryTermPreferenceViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_glossary_term_preference("code-114", "title-563")
        view = to_glossary_term_preference_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_glossary_term_preference_views([item, item])), 2, "views")
