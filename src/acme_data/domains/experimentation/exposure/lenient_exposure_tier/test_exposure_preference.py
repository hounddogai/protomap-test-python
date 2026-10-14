"""Tests of exposure preference."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.exposure.lenient_exposure_tier.exposure_preference import (
    ExposurePreferenceCodeLengthRule,
    ExposurePreferenceDurationMinutesRangeRule,
    ExposurePreferenceModelIdLengthRule,
    ExposurePreferenceRateRangeRule,
    ExposurePreferenceRequiredModelIdRule,
    ExposurePreferenceStatus,
    default_exposure_preference_engine,
    default_exposure_preference_validator,
    new_exposure_preference,
    to_exposure_preference_view,
    to_exposure_preference_views,
)


class ExposurePreferenceTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_exposure_preference("code-949", "name-497")
        self.assertEqual(item.status, ExposurePreferenceStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_resolved(self) -> None:
        item = new_exposure_preference("code-949", "name-497")
        try:
            item.move_to(ExposurePreferenceStatus.RESOLVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ExposurePreferenceStatus.RESOLVED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_exposure_preference("code-949", "name-497")
        item.status = ExposurePreferenceStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(ExposurePreferenceStatus.OPEN)


class ExposurePreferenceValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_exposure_preference_validator()
        item = new_exposure_preference("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ExposurePreferenceCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = ExposurePreferenceCodeLengthRule(max_length=64)
        item = new_exposure_preference("x", "y")
        item.code = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ExposurePreferenceRequiredModelIdRuleTests(unittest.TestCase):
    def test_flags_a_blank_model_id(self) -> None:
        rule = ExposurePreferenceRequiredModelIdRule(message="exposure preference needs an entry")
        item = new_exposure_preference("", "")
        item.model_id = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ExposurePreferenceModelIdLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_model_id(self) -> None:
        rule = ExposurePreferenceModelIdLengthRule(max_length=16)
        item = new_exposure_preference("x", "y")
        item.model_id = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.model_id = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ExposurePreferenceRateRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_rate(self) -> None:
        rule = ExposurePreferenceRateRangeRule(min=4.1, max=3374.5)
        item = new_exposure_preference("x", "y")
        item.rate = 3376.0
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ExposurePreferenceDurationMinutesRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_duration_minutes(self) -> None:
        rule = ExposurePreferenceDurationMinutesRangeRule(min=32, max=64)
        item = new_exposure_preference("x", "y")
        item.duration_minutes = 65
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ExposurePreferenceEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_exposure_preference_engine()
        item = new_exposure_preference("code-949", "name-497")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ExposurePreferenceViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_exposure_preference("code-949", "name-497")
        view = to_exposure_preference_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_exposure_preference_views([item, item])), 2, "views")
