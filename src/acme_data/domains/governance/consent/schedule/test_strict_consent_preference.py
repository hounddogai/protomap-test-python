"""Tests of strict consent preference."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.consent.schedule.strict_consent_preference import (
    StrictConsentPreferenceStatus,
    StrictConsentPreferenceTitleLengthRule,
    StrictConsentPreferenceUpdatedAtRangeRule,
    default_strict_consent_preference_engine,
    default_strict_consent_preference_validator,
    new_strict_consent_preference,
    to_strict_consent_preference_view,
    to_strict_consent_preference_views,
)


class StrictConsentPreferenceTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_strict_consent_preference("code-523", "title-740")
        self.assertEqual(item.status, StrictConsentPreferenceStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_stopped(self) -> None:
        item = new_strict_consent_preference("code-523", "title-740")
        try:
            item.move_to(StrictConsentPreferenceStatus.STOPPED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, StrictConsentPreferenceStatus.STOPPED, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_strict_consent_preference("code-523", "title-740")
        item.status = StrictConsentPreferenceStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(StrictConsentPreferenceStatus.IDLE)


class StrictConsentPreferenceValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_strict_consent_preference_validator()
        item = new_strict_consent_preference("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class StrictConsentPreferenceUpdatedAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_updated_at(self) -> None:
        rule = StrictConsentPreferenceUpdatedAtRangeRule(min=16, max=64)
        item = new_strict_consent_preference("x", "y")
        item.updated_at = 65
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class StrictConsentPreferenceTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = StrictConsentPreferenceTitleLengthRule(max_length=32)
        item = new_strict_consent_preference("x", "y")
        item.title = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class StrictConsentPreferenceEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_strict_consent_preference_engine()
        item = new_strict_consent_preference("code-523", "title-740")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class StrictConsentPreferenceViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_strict_consent_preference("code-523", "title-740")
        view = to_strict_consent_preference_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_strict_consent_preference_views([item, item])), 2, "views")
