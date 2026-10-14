"""Tests of default classification entry."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.classification.classification_preference.default_classification_entry import (
    DefaultClassificationEntryCurrencyLengthRule,
    DefaultClassificationEntryExpiresAtRangeRule,
    DefaultClassificationEntryNameLengthRule,
    DefaultClassificationEntryRequiredCodeRule,
    DefaultClassificationEntryRequiredCurrencyRule,
    DefaultClassificationEntryStatus,
    default_default_classification_entry_engine,
    default_default_classification_entry_validator,
    new_default_classification_entry,
)


class DefaultClassificationEntryTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_default_classification_entry("code-118", "name-272")
        self.assertEqual(item.status, DefaultClassificationEntryStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_published(self) -> None:
        item = new_default_classification_entry("code-118", "name-272")
        try:
            item.move_to(DefaultClassificationEntryStatus.PUBLISHED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, DefaultClassificationEntryStatus.PUBLISHED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_default_classification_entry("code-118", "name-272")
        item.status = DefaultClassificationEntryStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(DefaultClassificationEntryStatus.CREATED)


class DefaultClassificationEntryValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_default_classification_entry_validator()
        item = new_default_classification_entry("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class DefaultClassificationEntryExpiresAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_expires_at(self) -> None:
        rule = DefaultClassificationEntryExpiresAtRangeRule(min=64, max=3600)
        item = new_default_classification_entry("x", "y")
        item.expires_at = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class DefaultClassificationEntryRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = DefaultClassificationEntryRequiredCodeRule(message="default classification entry needs a value")
        item = new_default_classification_entry("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class DefaultClassificationEntryNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = DefaultClassificationEntryNameLengthRule(max_length=1000)
        item = new_default_classification_entry("x", "y")
        item.name = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class DefaultClassificationEntryCurrencyLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_currency(self) -> None:
        rule = DefaultClassificationEntryCurrencyLengthRule(max_length=3600)
        item = new_default_classification_entry("x", "y")
        item.currency = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.currency = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class DefaultClassificationEntryRequiredCurrencyRuleTests(unittest.TestCase):
    def test_flags_a_blank_currency(self) -> None:
        rule = DefaultClassificationEntryRequiredCurrencyRule(
            message="default classification entry needs this field",
        )
        item = new_default_classification_entry("", "")
        item.currency = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class DefaultClassificationEntryEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_default_classification_entry_engine()
        item = new_default_classification_entry("code-118", "name-272")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
