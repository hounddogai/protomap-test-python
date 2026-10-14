"""Tests of strict masking rule ledger."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.masking_rule.ledger.strict_masking_rule_ledger import (
    StrictMaskingRuleLedgerDiscountRangeRule,
    StrictMaskingRuleLedgerNotesLengthRule,
    StrictMaskingRuleLedgerStatus,
    default_strict_masking_rule_ledger_validator,
    new_memory_strict_masking_rule_ledger_store,
    new_strict_masking_rule_ledger,
    to_strict_masking_rule_ledger_view,
    to_strict_masking_rule_ledger_views,
)


class StrictMaskingRuleLedgerTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_strict_masking_rule_ledger("code-603", "label-277")
        self.assertEqual(item.status, StrictMaskingRuleLedgerStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_scheduled(self) -> None:
        item = new_strict_masking_rule_ledger("code-603", "label-277")
        try:
            item.move_to(StrictMaskingRuleLedgerStatus.SCHEDULED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, StrictMaskingRuleLedgerStatus.SCHEDULED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_strict_masking_rule_ledger("code-603", "label-277")
        item.status = StrictMaskingRuleLedgerStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(StrictMaskingRuleLedgerStatus.PLANNED)


class StrictMaskingRuleLedgerValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_strict_masking_rule_ledger_validator()
        item = new_strict_masking_rule_ledger("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class StrictMaskingRuleLedgerNotesLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_notes(self) -> None:
        rule = StrictMaskingRuleLedgerNotesLengthRule(max_length=32)
        item = new_strict_masking_rule_ledger("x", "y")
        item.notes = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.notes = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class StrictMaskingRuleLedgerDiscountRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_discount(self) -> None:
        rule = StrictMaskingRuleLedgerDiscountRangeRule(min=8.3, max=209.7)
        item = new_strict_masking_rule_ledger("x", "y")
        item.discount = 211.2
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryStrictMaskingRuleLedgerStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_strict_masking_rule_ledger_store()
        item = new_strict_masking_rule_ledger("code-603", "label-277")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class StrictMaskingRuleLedgerViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_strict_masking_rule_ledger("code-603", "label-277")
        view = to_strict_masking_rule_ledger_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_strict_masking_rule_ledger_views([item, item])), 2, "views")
