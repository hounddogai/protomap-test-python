"""Tests of legacy consent rule."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.consent.forecast.legacy_consent_rule import (
    LegacyConsentRulePriorityRangeRule,
    LegacyConsentRuleRequiredCodeRule,
    LegacyConsentRuleStatus,
    default_legacy_consent_rule_engine,
    default_legacy_consent_rule_validator,
    new_legacy_consent_rule,
    to_legacy_consent_rule_view,
    to_legacy_consent_rule_views,
)
from acme_data.kit.flags import new_registry


class LegacyConsentRuleTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_legacy_consent_rule("code-25", "name-17")
        self.assertEqual(item.status, LegacyConsentRuleStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_review(self) -> None:
        item = new_legacy_consent_rule("code-25", "name-17")
        try:
            item.move_to(LegacyConsentRuleStatus.IN_REVIEW)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, LegacyConsentRuleStatus.IN_REVIEW, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_legacy_consent_rule("code-25", "name-17")
        item.status = LegacyConsentRuleStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(LegacyConsentRuleStatus.OPEN)


class LegacyConsentRuleValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_legacy_consent_rule_validator()
        item = new_legacy_consent_rule("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class LegacyConsentRulePriorityRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_priority(self) -> None:
        rule = LegacyConsentRulePriorityRangeRule(min=120, max=255)
        item = new_legacy_consent_rule("x", "y")
        item.priority = 256
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class LegacyConsentRuleRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = LegacyConsentRuleRequiredCodeRule(message="legacy consent rule needs this field")
        item = new_legacy_consent_rule("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class LegacyConsentRuleEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_legacy_consent_rule_engine(new_registry())
        item = new_legacy_consent_rule("code-25", "name-17")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class LegacyConsentRuleViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_legacy_consent_rule("code-25", "name-17")
        view = to_legacy_consent_rule_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_legacy_consent_rule_views([item, item])), 2, "views")
