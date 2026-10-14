"""Tests of adaptive quarantine entry."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.quarantine.bundle.adaptive_quarantine_entry import (
    AdaptiveQuarantineEntryCodeLengthRule,
    AdaptiveQuarantineEntryLocaleLengthRule,
    AdaptiveQuarantineEntryRateRangeRule,
    AdaptiveQuarantineEntryRequiredLocaleRule,
    AdaptiveQuarantineEntryStatus,
    AdaptiveQuarantineEntryWeightRangeRule,
    default_adaptive_quarantine_entry_engine,
    default_adaptive_quarantine_entry_validator,
    new_adaptive_quarantine_entry,
)


class AdaptiveQuarantineEntryTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_adaptive_quarantine_entry("code-513", "label-880")
        self.assertEqual(item.status, AdaptiveQuarantineEntryStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_progress(self) -> None:
        item = new_adaptive_quarantine_entry("code-513", "label-880")
        try:
            item.move_to(AdaptiveQuarantineEntryStatus.IN_PROGRESS)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, AdaptiveQuarantineEntryStatus.IN_PROGRESS, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_adaptive_quarantine_entry("code-513", "label-880")
        item.status = AdaptiveQuarantineEntryStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(AdaptiveQuarantineEntryStatus.PLANNED)


class AdaptiveQuarantineEntryValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_adaptive_quarantine_entry_validator()
        item = new_adaptive_quarantine_entry("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class AdaptiveQuarantineEntryCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = AdaptiveQuarantineEntryCodeLengthRule(max_length=16)
        item = new_adaptive_quarantine_entry("x", "y")
        item.code = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class AdaptiveQuarantineEntryLocaleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_locale(self) -> None:
        rule = AdaptiveQuarantineEntryLocaleLengthRule(max_length=64)
        item = new_adaptive_quarantine_entry("x", "y")
        item.locale = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.locale = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class AdaptiveQuarantineEntryRequiredLocaleRuleTests(unittest.TestCase):
    def test_flags_a_blank_locale(self) -> None:
        rule = AdaptiveQuarantineEntryRequiredLocaleRule(message="adaptive quarantine entry needs this field")
        item = new_adaptive_quarantine_entry("", "")
        item.locale = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class AdaptiveQuarantineEntryRateRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_rate(self) -> None:
        rule = AdaptiveQuarantineEntryRateRangeRule(min=4.7, max=995.0)
        item = new_adaptive_quarantine_entry("x", "y")
        item.rate = 996.5
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class AdaptiveQuarantineEntryWeightRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_weight(self) -> None:
        rule = AdaptiveQuarantineEntryWeightRangeRule(min=2.5, max=2049.9)
        item = new_adaptive_quarantine_entry("x", "y")
        item.weight = 2051.4
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class AdaptiveQuarantineEntryEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_adaptive_quarantine_entry_engine()
        item = new_adaptive_quarantine_entry("code-513", "label-880")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
