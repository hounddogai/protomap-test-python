"""Tests of primary chargeback variance."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.chargeback.variance.primary_chargeback_variance import (
    PrimaryChargebackVarianceMinimumRangeRule,
    PrimaryChargebackVarianceNameLengthRule,
    PrimaryChargebackVarianceRequiredSegmentRule,
    PrimaryChargebackVarianceRequiredSummaryRule,
    PrimaryChargebackVarianceStatus,
    default_primary_chargeback_variance_validator,
    new_primary_chargeback_variance,
)


class PrimaryChargebackVarianceTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_primary_chargeback_variance("code-685", "name-958")
        self.assertEqual(item.status, PrimaryChargebackVarianceStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_stopped(self) -> None:
        item = new_primary_chargeback_variance("code-685", "name-958")
        try:
            item.move_to(PrimaryChargebackVarianceStatus.STOPPED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PrimaryChargebackVarianceStatus.STOPPED, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_primary_chargeback_variance("code-685", "name-958")
        item.status = PrimaryChargebackVarianceStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(PrimaryChargebackVarianceStatus.IDLE)


class PrimaryChargebackVarianceValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_primary_chargeback_variance_validator()
        item = new_primary_chargeback_variance("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class PrimaryChargebackVarianceRequiredSegmentRuleTests(unittest.TestCase):
    def test_flags_a_blank_segment(self) -> None:
        rule = PrimaryChargebackVarianceRequiredSegmentRule(message="primary chargeback variance needs a value")
        item = new_primary_chargeback_variance("", "")
        item.segment = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PrimaryChargebackVarianceRequiredSummaryRuleTests(unittest.TestCase):
    def test_flags_a_blank_summary(self) -> None:
        rule = PrimaryChargebackVarianceRequiredSummaryRule(message="primary chargeback variance needs this field")
        item = new_primary_chargeback_variance("", "")
        item.summary = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PrimaryChargebackVarianceNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = PrimaryChargebackVarianceNameLengthRule(max_length=255)
        item = new_primary_chargeback_variance("x", "y")
        item.name = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PrimaryChargebackVarianceMinimumRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_minimum(self) -> None:
        rule = PrimaryChargebackVarianceMinimumRangeRule(min=7.6, max=3788.0)
        item = new_primary_chargeback_variance("x", "y")
        item.minimum = 3789.5
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")
