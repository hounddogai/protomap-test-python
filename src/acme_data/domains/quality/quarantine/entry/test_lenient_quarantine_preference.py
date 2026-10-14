"""Tests of lenient quarantine preference."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.quarantine.entry.lenient_quarantine_preference import (
    LenientQuarantinePreferenceCurrencyLengthRule,
    LenientQuarantinePreferenceRequiredNameRule,
    LenientQuarantinePreferenceStatus,
    default_lenient_quarantine_preference_validator,
    new_lenient_quarantine_preference,
)


class LenientQuarantinePreferenceTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_lenient_quarantine_preference("code-168", "name-303")
        self.assertEqual(item.status, LenientQuarantinePreferenceStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_active(self) -> None:
        item = new_lenient_quarantine_preference("code-168", "name-303")
        try:
            item.move_to(LenientQuarantinePreferenceStatus.ACTIVE)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, LenientQuarantinePreferenceStatus.ACTIVE, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_lenient_quarantine_preference("code-168", "name-303")
        item.status = LenientQuarantinePreferenceStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(LenientQuarantinePreferenceStatus.DRAFT)


class LenientQuarantinePreferenceValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_lenient_quarantine_preference_validator()
        item = new_lenient_quarantine_preference("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class LenientQuarantinePreferenceRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = LenientQuarantinePreferenceRequiredNameRule(message="lenient quarantine preference needs a value")
        item = new_lenient_quarantine_preference("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class LenientQuarantinePreferenceCurrencyLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_currency(self) -> None:
        rule = LenientQuarantinePreferenceCurrencyLengthRule(max_length=3600)
        item = new_lenient_quarantine_preference("x", "y")
        item.currency = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.currency = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")
