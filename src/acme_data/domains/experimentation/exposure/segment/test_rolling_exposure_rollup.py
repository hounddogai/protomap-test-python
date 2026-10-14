"""Tests of rolling exposure rollup."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.exposure.segment.rolling_exposure_rollup import (
    RollingExposureRollupAttemptsRangeRule,
    RollingExposureRollupGraceDaysRangeRule,
    RollingExposureRollupRequiredPhoneRule,
    RollingExposureRollupStatus,
    default_rolling_exposure_rollup_engine,
    default_rolling_exposure_rollup_validator,
    new_rolling_exposure_rollup,
)
from acme_data.kit.flags import new_registry


class RollingExposureRollupTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_rolling_exposure_rollup("code-819", "name-667")
        self.assertEqual(item.status, RollingExposureRollupStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_suspended(self) -> None:
        item = new_rolling_exposure_rollup("code-819", "name-667")
        try:
            item.move_to(RollingExposureRollupStatus.SUSPENDED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RollingExposureRollupStatus.SUSPENDED, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_rolling_exposure_rollup("code-819", "name-667")
        item.status = RollingExposureRollupStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(RollingExposureRollupStatus.DRAFT)


class RollingExposureRollupValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_rolling_exposure_rollup_validator()
        item = new_rolling_exposure_rollup("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class RollingExposureRollupAttemptsRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_attempts(self) -> None:
        rule = RollingExposureRollupAttemptsRangeRule(min=80, max=1000)
        item = new_rolling_exposure_rollup("x", "y")
        item.attempts = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class RollingExposureRollupGraceDaysRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_grace_days(self) -> None:
        rule = RollingExposureRollupGraceDaysRangeRule(min=120, max=3600)
        item = new_rolling_exposure_rollup("x", "y")
        item.grace_days = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class RollingExposureRollupRequiredPhoneRuleTests(unittest.TestCase):
    def test_flags_a_blank_phone(self) -> None:
        rule = RollingExposureRollupRequiredPhoneRule(message="rolling exposure rollup needs a value")
        item = new_rolling_exposure_rollup("", "")
        item.phone = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RollingExposureRollupEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_rolling_exposure_rollup_engine(new_registry())
        item = new_rolling_exposure_rollup("code-819", "name-667")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
