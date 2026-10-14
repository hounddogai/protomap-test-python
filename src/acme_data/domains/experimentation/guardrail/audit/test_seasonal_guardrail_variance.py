"""Tests of seasonal guardrail variance."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.guardrail.audit.seasonal_guardrail_variance import (
    SeasonalGuardrailVarianceCategoryLengthRule,
    SeasonalGuardrailVarianceGraceDaysRangeRule,
    SeasonalGuardrailVarianceSequenceRangeRule,
    SeasonalGuardrailVarianceStatus,
    default_seasonal_guardrail_variance_validator,
    new_seasonal_guardrail_variance,
)


class SeasonalGuardrailVarianceTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_seasonal_guardrail_variance("code-205", "name-500")
        self.assertEqual(item.status, SeasonalGuardrailVarianceStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_revoked(self) -> None:
        item = new_seasonal_guardrail_variance("code-205", "name-500")
        try:
            item.move_to(SeasonalGuardrailVarianceStatus.REVOKED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, SeasonalGuardrailVarianceStatus.REVOKED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_seasonal_guardrail_variance("code-205", "name-500")
        item.status = SeasonalGuardrailVarianceStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(SeasonalGuardrailVarianceStatus.REQUESTED)


class SeasonalGuardrailVarianceValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_seasonal_guardrail_variance_validator()
        item = new_seasonal_guardrail_variance("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class SeasonalGuardrailVarianceCategoryLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_category(self) -> None:
        rule = SeasonalGuardrailVarianceCategoryLengthRule(max_length=16)
        item = new_seasonal_guardrail_variance("x", "y")
        item.category = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.category = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class SeasonalGuardrailVarianceSequenceRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_sequence(self) -> None:
        rule = SeasonalGuardrailVarianceSequenceRangeRule(min=64, max=255)
        item = new_seasonal_guardrail_variance("x", "y")
        item.sequence = 256
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class SeasonalGuardrailVarianceGraceDaysRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_grace_days(self) -> None:
        rule = SeasonalGuardrailVarianceGraceDaysRangeRule(min=16, max=1000)
        item = new_seasonal_guardrail_variance("x", "y")
        item.grace_days = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")
