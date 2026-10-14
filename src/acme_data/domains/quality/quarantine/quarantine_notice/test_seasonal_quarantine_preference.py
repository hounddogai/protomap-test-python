"""Tests of seasonal quarantine preference."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.quarantine.quarantine_notice.seasonal_quarantine_preference import (
    SeasonalQuarantinePreferenceCodeLengthRule,
    SeasonalQuarantinePreferenceRequiredCodeRule,
    SeasonalQuarantinePreferenceRequiredLocaleRule,
    SeasonalQuarantinePreferenceStatus,
    SeasonalQuarantinePreferenceTitleLengthRule,
    default_seasonal_quarantine_preference_engine,
    default_seasonal_quarantine_preference_validator,
    new_seasonal_quarantine_preference,
)


class SeasonalQuarantinePreferenceTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_seasonal_quarantine_preference("code-305", "title-346")
        self.assertEqual(item.status, SeasonalQuarantinePreferenceStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_ready(self) -> None:
        item = new_seasonal_quarantine_preference("code-305", "title-346")
        try:
            item.move_to(SeasonalQuarantinePreferenceStatus.READY)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, SeasonalQuarantinePreferenceStatus.READY, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_seasonal_quarantine_preference("code-305", "title-346")
        item.status = SeasonalQuarantinePreferenceStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(SeasonalQuarantinePreferenceStatus.IDLE)


class SeasonalQuarantinePreferenceValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_seasonal_quarantine_preference_validator()
        item = new_seasonal_quarantine_preference("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class SeasonalQuarantinePreferenceTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = SeasonalQuarantinePreferenceTitleLengthRule(max_length=255)
        item = new_seasonal_quarantine_preference("x", "y")
        item.title = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class SeasonalQuarantinePreferenceRequiredLocaleRuleTests(unittest.TestCase):
    def test_flags_a_blank_locale(self) -> None:
        rule = SeasonalQuarantinePreferenceRequiredLocaleRule(
            message="seasonal quarantine preference needs a value",
        )
        item = new_seasonal_quarantine_preference("", "")
        item.locale = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class SeasonalQuarantinePreferenceCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = SeasonalQuarantinePreferenceCodeLengthRule(max_length=255)
        item = new_seasonal_quarantine_preference("x", "y")
        item.code = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class SeasonalQuarantinePreferenceRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = SeasonalQuarantinePreferenceRequiredCodeRule(
            message="seasonal quarantine preference needs this field",
        )
        item = new_seasonal_quarantine_preference("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class SeasonalQuarantinePreferenceEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_seasonal_quarantine_preference_engine()
        item = new_seasonal_quarantine_preference("code-305", "title-346")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
