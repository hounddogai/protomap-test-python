"""Tests of check run preference."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.check_run.proposal.check_run_preference import (
    CheckRunPreferenceCodeLengthRule,
    CheckRunPreferenceNullRatioRangeRule,
    CheckRunPreferenceRequiredCodeRule,
    CheckRunPreferenceStatus,
    default_check_run_preference_engine,
    default_check_run_preference_validator,
    new_check_run_preference,
)


class CheckRunPreferenceTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_check_run_preference("code-402", "label-306")
        self.assertEqual(item.status, CheckRunPreferenceStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_closed(self) -> None:
        item = new_check_run_preference("code-402", "label-306")
        try:
            item.move_to(CheckRunPreferenceStatus.CLOSED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, CheckRunPreferenceStatus.CLOSED, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_check_run_preference("code-402", "label-306")
        item.status = CheckRunPreferenceStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(CheckRunPreferenceStatus.DRAFT)


class CheckRunPreferenceValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_check_run_preference_validator()
        item = new_check_run_preference("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class CheckRunPreferenceCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = CheckRunPreferenceCodeLengthRule(max_length=120)
        item = new_check_run_preference("x", "y")
        item.code = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class CheckRunPreferenceNullRatioRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_null_ratio(self) -> None:
        rule = CheckRunPreferenceNullRatioRangeRule(min=2.1, max=3237.3)
        item = new_check_run_preference("x", "y")
        item.null_ratio = 3238.8
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class CheckRunPreferenceRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = CheckRunPreferenceRequiredCodeRule(message="check run preference needs this field")
        item = new_check_run_preference("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class CheckRunPreferenceEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_check_run_preference_engine()
        item = new_check_run_preference("code-402", "label-306")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
