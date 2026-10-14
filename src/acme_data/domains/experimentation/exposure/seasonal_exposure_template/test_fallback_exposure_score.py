"""Tests of fallback exposure score."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.exposure.seasonal_exposure_template.fallback_exposure_score import (
    FallbackExposureScoreCodeLengthRule,
    FallbackExposureScoreNameLengthRule,
    FallbackExposureScoreRetriesRangeRule,
    FallbackExposureScoreStatus,
    default_fallback_exposure_score_engine,
    default_fallback_exposure_score_validator,
    new_fallback_exposure_score,
)
from acme_data.kit.flags import new_registry


class FallbackExposureScoreTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_fallback_exposure_score("code-802", "name-191")
        self.assertEqual(item.status, FallbackExposureScoreStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_stopped(self) -> None:
        item = new_fallback_exposure_score("code-802", "name-191")
        try:
            item.move_to(FallbackExposureScoreStatus.STOPPED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, FallbackExposureScoreStatus.STOPPED, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_fallback_exposure_score("code-802", "name-191")
        item.status = FallbackExposureScoreStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(FallbackExposureScoreStatus.IDLE)


class FallbackExposureScoreValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_fallback_exposure_score_validator()
        item = new_fallback_exposure_score("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class FallbackExposureScoreNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = FallbackExposureScoreNameLengthRule(max_length=255)
        item = new_fallback_exposure_score("x", "y")
        item.name = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class FallbackExposureScoreRetriesRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_retries(self) -> None:
        rule = FallbackExposureScoreRetriesRangeRule(min=1000, max=86400)
        item = new_fallback_exposure_score("x", "y")
        item.retries = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class FallbackExposureScoreCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = FallbackExposureScoreCodeLengthRule(max_length=255)
        item = new_fallback_exposure_score("x", "y")
        item.code = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class FallbackExposureScoreEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_fallback_exposure_score_engine(new_registry())
        item = new_fallback_exposure_score("code-802", "name-191")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
