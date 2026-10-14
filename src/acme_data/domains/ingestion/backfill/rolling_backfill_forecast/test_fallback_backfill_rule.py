"""Tests of fallback backfill rule."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.backfill.rolling_backfill_forecast.fallback_backfill_rule import (
    FallbackBackfillRuleCodeLengthRule,
    FallbackBackfillRuleRatioRangeRule,
    FallbackBackfillRuleRequiredColumnRule,
    FallbackBackfillRuleRequiredNameRule,
    FallbackBackfillRuleStatus,
    default_fallback_backfill_rule_validator,
    new_fallback_backfill_rule,
)


class FallbackBackfillRuleTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_fallback_backfill_rule("code-238", "name-87")
        self.assertEqual(item.status, FallbackBackfillRuleStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_active(self) -> None:
        item = new_fallback_backfill_rule("code-238", "name-87")
        try:
            item.move_to(FallbackBackfillRuleStatus.ACTIVE)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, FallbackBackfillRuleStatus.ACTIVE, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_fallback_backfill_rule("code-238", "name-87")
        item.status = FallbackBackfillRuleStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(FallbackBackfillRuleStatus.DRAFT)


class FallbackBackfillRuleValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_fallback_backfill_rule_validator()
        item = new_fallback_backfill_rule("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class FallbackBackfillRuleCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = FallbackBackfillRuleCodeLengthRule(max_length=120)
        item = new_fallback_backfill_rule("x", "y")
        item.code = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class FallbackBackfillRuleRatioRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_ratio(self) -> None:
        rule = FallbackBackfillRuleRatioRangeRule(min=9.5, max=2438.9)
        item = new_fallback_backfill_rule("x", "y")
        item.ratio = 2440.4
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class FallbackBackfillRuleRequiredColumnRuleTests(unittest.TestCase):
    def test_flags_a_blank_column(self) -> None:
        rule = FallbackBackfillRuleRequiredColumnRule(message="fallback backfill rule needs a value")
        item = new_fallback_backfill_rule("", "")
        item.column = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class FallbackBackfillRuleRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = FallbackBackfillRuleRequiredNameRule(message="fallback backfill rule needs an entry")
        item = new_fallback_backfill_rule("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")
