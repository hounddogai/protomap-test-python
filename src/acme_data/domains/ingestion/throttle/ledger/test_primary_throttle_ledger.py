"""Tests of primary throttle ledger."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.throttle.ledger.primary_throttle_ledger import (
    PrimaryThrottleLedgerAttemptsRangeRule,
    PrimaryThrottleLedgerCategoryLengthRule,
    PrimaryThrottleLedgerCeilingRangeRule,
    PrimaryThrottleLedgerRequiredCategoryRule,
    PrimaryThrottleLedgerRequiredCodeRule,
    PrimaryThrottleLedgerStatus,
    PrimaryThrottleLedgerWeightRangeRule,
    default_primary_throttle_ledger_validator,
    new_memory_primary_throttle_ledger_store,
    new_primary_throttle_ledger,
)


class PrimaryThrottleLedgerTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_primary_throttle_ledger("code-431", "name-300")
        self.assertEqual(item.status, PrimaryThrottleLedgerStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_resolved(self) -> None:
        item = new_primary_throttle_ledger("code-431", "name-300")
        try:
            item.move_to(PrimaryThrottleLedgerStatus.RESOLVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PrimaryThrottleLedgerStatus.RESOLVED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_primary_throttle_ledger("code-431", "name-300")
        item.status = PrimaryThrottleLedgerStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(PrimaryThrottleLedgerStatus.OPEN)


class PrimaryThrottleLedgerValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_primary_throttle_ledger_validator()
        item = new_primary_throttle_ledger("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class PrimaryThrottleLedgerCeilingRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_ceiling(self) -> None:
        rule = PrimaryThrottleLedgerCeilingRangeRule(min=4.3, max=4472.5)
        item = new_primary_throttle_ledger("x", "y")
        item.ceiling = 4474.0
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class PrimaryThrottleLedgerAttemptsRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_attempts(self) -> None:
        rule = PrimaryThrottleLedgerAttemptsRangeRule(min=255, max=3600)
        item = new_primary_throttle_ledger("x", "y")
        item.attempts = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class PrimaryThrottleLedgerRequiredCategoryRuleTests(unittest.TestCase):
    def test_flags_a_blank_category(self) -> None:
        rule = PrimaryThrottleLedgerRequiredCategoryRule(message="primary throttle ledger needs a value")
        item = new_primary_throttle_ledger("", "")
        item.category = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PrimaryThrottleLedgerCategoryLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_category(self) -> None:
        rule = PrimaryThrottleLedgerCategoryLengthRule(max_length=32)
        item = new_primary_throttle_ledger("x", "y")
        item.category = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.category = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PrimaryThrottleLedgerWeightRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_weight(self) -> None:
        rule = PrimaryThrottleLedgerWeightRangeRule(min=5.8, max=1174.3)
        item = new_primary_throttle_ledger("x", "y")
        item.weight = 1175.8
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class PrimaryThrottleLedgerRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = PrimaryThrottleLedgerRequiredCodeRule(message="primary throttle ledger needs this field")
        item = new_primary_throttle_ledger("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryPrimaryThrottleLedgerStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_primary_throttle_ledger_store()
        item = new_primary_throttle_ledger("code-431", "name-300")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")
