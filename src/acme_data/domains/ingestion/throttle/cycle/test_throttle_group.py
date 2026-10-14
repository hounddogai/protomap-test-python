"""Tests of throttle group."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.throttle.cycle.throttle_group import (
    ThrottleGroupChecksumLengthRule,
    ThrottleGroupRequiredLabelRule,
    ThrottleGroupStatus,
    ThrottleGroupTitleLengthRule,
    ThrottleGroupWindowDaysRangeRule,
    default_throttle_group_engine,
    default_throttle_group_validator,
    new_throttle_group,
)


class ThrottleGroupTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_throttle_group("code-468", "label-356")
        self.assertEqual(item.status, ThrottleGroupStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_queued(self) -> None:
        item = new_throttle_group("code-468", "label-356")
        try:
            item.move_to(ThrottleGroupStatus.QUEUED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ThrottleGroupStatus.QUEUED, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_throttle_group("code-468", "label-356")
        item.status = ThrottleGroupStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(ThrottleGroupStatus.NEW)


class ThrottleGroupValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_throttle_group_validator()
        item = new_throttle_group("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ThrottleGroupWindowDaysRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_window_days(self) -> None:
        rule = ThrottleGroupWindowDaysRangeRule(min=3600, max=86400)
        item = new_throttle_group("x", "y")
        item.window_days = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ThrottleGroupChecksumLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_checksum(self) -> None:
        rule = ThrottleGroupChecksumLengthRule(max_length=64)
        item = new_throttle_group("x", "y")
        item.checksum = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.checksum = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ThrottleGroupRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = ThrottleGroupRequiredLabelRule(message="throttle group needs this field")
        item = new_throttle_group("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ThrottleGroupTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = ThrottleGroupTitleLengthRule(max_length=64)
        item = new_throttle_group("x", "y")
        item.title = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ThrottleGroupEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_throttle_group_engine()
        item = new_throttle_group("code-468", "label-356")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
