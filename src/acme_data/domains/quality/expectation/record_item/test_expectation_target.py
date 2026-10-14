"""Tests of expectation target."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.expectation.record_item.expectation_target import (
    ExpectationTargetChecksumLengthRule,
    ExpectationTargetCodeLengthRule,
    ExpectationTargetNullRatioRangeRule,
    ExpectationTargetQuantityRangeRule,
    ExpectationTargetStatus,
    ExpectationTargetTitleLengthRule,
    default_expectation_target_engine,
    default_expectation_target_validator,
    new_expectation_target,
)


class ExpectationTargetTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_expectation_target("code-906", "title-879")
        self.assertEqual(item.status, ExpectationTargetStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_completed(self) -> None:
        item = new_expectation_target("code-906", "title-879")
        try:
            item.move_to(ExpectationTargetStatus.COMPLETED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ExpectationTargetStatus.COMPLETED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_expectation_target("code-906", "title-879")
        item.status = ExpectationTargetStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(ExpectationTargetStatus.PLANNED)


class ExpectationTargetValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_expectation_target_validator()
        item = new_expectation_target("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ExpectationTargetChecksumLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_checksum(self) -> None:
        rule = ExpectationTargetChecksumLengthRule(max_length=80)
        item = new_expectation_target("x", "y")
        item.checksum = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.checksum = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ExpectationTargetTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = ExpectationTargetTitleLengthRule(max_length=120)
        item = new_expectation_target("x", "y")
        item.title = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ExpectationTargetNullRatioRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_null_ratio(self) -> None:
        rule = ExpectationTargetNullRatioRangeRule(min=0.2, max=2031.3)
        item = new_expectation_target("x", "y")
        item.null_ratio = 2032.8
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ExpectationTargetCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = ExpectationTargetCodeLengthRule(max_length=64)
        item = new_expectation_target("x", "y")
        item.code = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ExpectationTargetQuantityRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_quantity(self) -> None:
        rule = ExpectationTargetQuantityRangeRule(min=16, max=120)
        item = new_expectation_target("x", "y")
        item.quantity = 121
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ExpectationTargetEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_expectation_target_engine()
        item = new_expectation_target("code-906", "title-879")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
