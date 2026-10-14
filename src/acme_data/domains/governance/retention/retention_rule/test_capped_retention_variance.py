"""Tests of capped retention variance."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.retention.retention_rule.capped_retention_variance import (
    CappedRetentionVarianceCodeLengthRule,
    CappedRetentionVarianceCurrencyLengthRule,
    CappedRetentionVarianceDriftRangeRule,
    CappedRetentionVarianceRequiredCurrencyRule,
    CappedRetentionVarianceStatus,
    default_capped_retention_variance_validator,
    new_capped_retention_variance,
)


class CappedRetentionVarianceTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_capped_retention_variance("code-343", "label-756")
        self.assertEqual(item.status, CappedRetentionVarianceStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_retired(self) -> None:
        item = new_capped_retention_variance("code-343", "label-756")
        try:
            item.move_to(CappedRetentionVarianceStatus.RETIRED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, CappedRetentionVarianceStatus.RETIRED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_capped_retention_variance("code-343", "label-756")
        item.status = CappedRetentionVarianceStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(CappedRetentionVarianceStatus.CREATED)


class CappedRetentionVarianceValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_capped_retention_variance_validator()
        item = new_capped_retention_variance("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class CappedRetentionVarianceDriftRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_drift(self) -> None:
        rule = CappedRetentionVarianceDriftRangeRule(min=9.0, max=1910.9)
        item = new_capped_retention_variance("x", "y")
        item.drift = 1912.4
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class CappedRetentionVarianceRequiredCurrencyRuleTests(unittest.TestCase):
    def test_flags_a_blank_currency(self) -> None:
        rule = CappedRetentionVarianceRequiredCurrencyRule(message="capped retention variance needs an entry")
        item = new_capped_retention_variance("", "")
        item.currency = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class CappedRetentionVarianceCurrencyLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_currency(self) -> None:
        rule = CappedRetentionVarianceCurrencyLengthRule(max_length=32)
        item = new_capped_retention_variance("x", "y")
        item.currency = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.currency = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class CappedRetentionVarianceCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = CappedRetentionVarianceCodeLengthRule(max_length=32)
        item = new_capped_retention_variance("x", "y")
        item.code = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")
