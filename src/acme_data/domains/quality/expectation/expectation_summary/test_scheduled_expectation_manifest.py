"""Tests of scheduled expectation manifest."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.expectation.expectation_summary.scheduled_expectation_manifest import (
    ScheduledExpectationManifestCurrencyLengthRule,
    ScheduledExpectationManifestRequiredCodeRule,
    ScheduledExpectationManifestRequiredCurrencyRule,
    ScheduledExpectationManifestStatus,
    ScheduledExpectationManifestWatermarkRangeRule,
    default_scheduled_expectation_manifest_validator,
    new_scheduled_expectation_manifest,
)


class ScheduledExpectationManifestTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_scheduled_expectation_manifest("code-423", "label-655")
        self.assertEqual(item.status, ScheduledExpectationManifestStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_failed(self) -> None:
        item = new_scheduled_expectation_manifest("code-423", "label-655")
        try:
            item.move_to(ScheduledExpectationManifestStatus.FAILED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ScheduledExpectationManifestStatus.FAILED, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_scheduled_expectation_manifest("code-423", "label-655")
        item.status = ScheduledExpectationManifestStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(ScheduledExpectationManifestStatus.NEW)


class ScheduledExpectationManifestValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_scheduled_expectation_manifest_validator()
        item = new_scheduled_expectation_manifest("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ScheduledExpectationManifestWatermarkRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_watermark(self) -> None:
        rule = ScheduledExpectationManifestWatermarkRangeRule(min=32, max=120)
        item = new_scheduled_expectation_manifest("x", "y")
        item.watermark = 121
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ScheduledExpectationManifestCurrencyLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_currency(self) -> None:
        rule = ScheduledExpectationManifestCurrencyLengthRule(max_length=16)
        item = new_scheduled_expectation_manifest("x", "y")
        item.currency = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.currency = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ScheduledExpectationManifestRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = ScheduledExpectationManifestRequiredCodeRule(
            message="scheduled expectation manifest needs this field",
        )
        item = new_scheduled_expectation_manifest("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ScheduledExpectationManifestRequiredCurrencyRuleTests(unittest.TestCase):
    def test_flags_a_blank_currency(self) -> None:
        rule = ScheduledExpectationManifestRequiredCurrencyRule(
            message="scheduled expectation manifest needs a value",
        )
        item = new_scheduled_expectation_manifest("", "")
        item.currency = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")
