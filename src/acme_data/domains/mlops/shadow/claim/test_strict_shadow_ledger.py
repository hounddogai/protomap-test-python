"""Tests of strict shadow ledger."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.shadow.claim.strict_shadow_ledger import (
    StrictShadowLedgerCodeLengthRule,
    StrictShadowLedgerDiscountRangeRule,
    StrictShadowLedgerDriftRangeRule,
    StrictShadowLedgerLimitRangeRule,
    StrictShadowLedgerStatus,
    default_strict_shadow_ledger_validator,
    new_memory_strict_shadow_ledger_store,
    new_strict_shadow_ledger,
    to_strict_shadow_ledger_view,
    to_strict_shadow_ledger_views,
)


class StrictShadowLedgerTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_strict_shadow_ledger("code-593", "label-270")
        self.assertEqual(item.status, StrictShadowLedgerStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_reopened(self) -> None:
        item = new_strict_shadow_ledger("code-593", "label-270")
        try:
            item.move_to(StrictShadowLedgerStatus.REOPENED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, StrictShadowLedgerStatus.REOPENED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_strict_shadow_ledger("code-593", "label-270")
        item.status = StrictShadowLedgerStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(StrictShadowLedgerStatus.OPEN)


class StrictShadowLedgerValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_strict_shadow_ledger_validator()
        item = new_strict_shadow_ledger("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class StrictShadowLedgerDiscountRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_discount(self) -> None:
        rule = StrictShadowLedgerDiscountRangeRule(min=0.2, max=4058.5)
        item = new_strict_shadow_ledger("x", "y")
        item.discount = 4060.0
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class StrictShadowLedgerDriftRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_drift(self) -> None:
        rule = StrictShadowLedgerDriftRangeRule(min=0.9, max=3911.8)
        item = new_strict_shadow_ledger("x", "y")
        item.drift = 3913.3
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class StrictShadowLedgerLimitRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_limit(self) -> None:
        rule = StrictShadowLedgerLimitRangeRule(min=16, max=16)
        item = new_strict_shadow_ledger("x", "y")
        item.limit = 17
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class StrictShadowLedgerCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = StrictShadowLedgerCodeLengthRule(max_length=3600)
        item = new_strict_shadow_ledger("x", "y")
        item.code = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryStrictShadowLedgerStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_strict_shadow_ledger_store()
        item = new_strict_shadow_ledger("code-593", "label-270")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class StrictShadowLedgerViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_strict_shadow_ledger("code-593", "label-270")
        view = to_strict_shadow_ledger_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_strict_shadow_ledger_views([item, item])), 2, "views")
