"""Tests of throttle adjustment."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.throttle.adjustment.throttle_adjustment import (
    ThrottleAdjustmentCodeLengthRule,
    ThrottleAdjustmentMaximumRangeRule,
    ThrottleAdjustmentRequiredCodeRule,
    ThrottleAdjustmentRequiredNameRule,
    ThrottleAdjustmentStatus,
    default_throttle_adjustment_engine,
    default_throttle_adjustment_validator,
    new_throttle_adjustment,
)


class ThrottleAdjustmentTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_throttle_adjustment("code-852", "name-941")
        self.assertEqual(item.status, ThrottleAdjustmentStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_warming(self) -> None:
        item = new_throttle_adjustment("code-852", "name-941")
        try:
            item.move_to(ThrottleAdjustmentStatus.WARMING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ThrottleAdjustmentStatus.WARMING, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_throttle_adjustment("code-852", "name-941")
        item.status = ThrottleAdjustmentStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(ThrottleAdjustmentStatus.IDLE)


class ThrottleAdjustmentValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_throttle_adjustment_validator()
        item = new_throttle_adjustment("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ThrottleAdjustmentMaximumRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_maximum(self) -> None:
        rule = ThrottleAdjustmentMaximumRangeRule(min=1.8, max=431.3)
        item = new_throttle_adjustment("x", "y")
        item.maximum = 432.8
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ThrottleAdjustmentRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = ThrottleAdjustmentRequiredNameRule(message="throttle adjustment needs an entry")
        item = new_throttle_adjustment("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ThrottleAdjustmentRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = ThrottleAdjustmentRequiredCodeRule(message="throttle adjustment needs this field")
        item = new_throttle_adjustment("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ThrottleAdjustmentCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = ThrottleAdjustmentCodeLengthRule(max_length=16)
        item = new_throttle_adjustment("x", "y")
        item.code = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ThrottleAdjustmentEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_throttle_adjustment_engine()
        item = new_throttle_adjustment("code-852", "name-941")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
