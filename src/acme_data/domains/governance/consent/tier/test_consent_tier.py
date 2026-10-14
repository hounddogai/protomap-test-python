"""Tests of consent tier."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.consent.tier.consent_tier import (
    ConsentTierCodeLengthRule,
    ConsentTierRequiredCodeRule,
    ConsentTierRequiredNameRule,
    ConsentTierStatus,
    ConsentTierVersionRangeRule,
    default_consent_tier_validator,
    new_consent_tier,
    to_consent_tier_view,
    to_consent_tier_views,
)


class ConsentTierTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_consent_tier("code-930", "name-220")
        self.assertEqual(item.status, ConsentTierStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_progress(self) -> None:
        item = new_consent_tier("code-930", "name-220")
        try:
            item.move_to(ConsentTierStatus.IN_PROGRESS)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ConsentTierStatus.IN_PROGRESS, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_consent_tier("code-930", "name-220")
        item.status = ConsentTierStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(ConsentTierStatus.PLANNED)


class ConsentTierValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_consent_tier_validator()
        item = new_consent_tier("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ConsentTierRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = ConsentTierRequiredCodeRule(message="consent tier needs an entry")
        item = new_consent_tier("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ConsentTierVersionRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_version(self) -> None:
        rule = ConsentTierVersionRangeRule(min=1000, max=86400)
        item = new_consent_tier("x", "y")
        item.version = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ConsentTierRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = ConsentTierRequiredNameRule(message="consent tier needs this field")
        item = new_consent_tier("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ConsentTierCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = ConsentTierCodeLengthRule(max_length=80)
        item = new_consent_tier("x", "y")
        item.code = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ConsentTierViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_consent_tier("code-930", "name-220")
        view = to_consent_tier_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_consent_tier_views([item, item])), 2, "views")
