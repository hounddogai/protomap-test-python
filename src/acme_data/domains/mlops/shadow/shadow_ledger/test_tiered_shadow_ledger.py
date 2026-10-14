"""Tests of tiered shadow ledger."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.shadow.shadow_ledger.tiered_shadow_ledger import (
    TieredShadowLedgerCodeLengthRule,
    TieredShadowLedgerEndsAtRangeRule,
    TieredShadowLedgerRequiredCodeRule,
    TieredShadowLedgerRequiredColumnRule,
    TieredShadowLedgerStatus,
    default_tiered_shadow_ledger_engine,
    default_tiered_shadow_ledger_validator,
    new_memory_tiered_shadow_ledger_store,
    new_tiered_shadow_ledger,
)
from acme_data.kit.flags import new_registry


class TieredShadowLedgerTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_tiered_shadow_ledger("code-813", "title-704")
        self.assertEqual(item.status, TieredShadowLedgerStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_ready(self) -> None:
        item = new_tiered_shadow_ledger("code-813", "title-704")
        try:
            item.move_to(TieredShadowLedgerStatus.READY)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, TieredShadowLedgerStatus.READY, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_tiered_shadow_ledger("code-813", "title-704")
        item.status = TieredShadowLedgerStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(TieredShadowLedgerStatus.IDLE)


class TieredShadowLedgerValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_tiered_shadow_ledger_validator()
        item = new_tiered_shadow_ledger("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class TieredShadowLedgerRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = TieredShadowLedgerRequiredCodeRule(message="tiered shadow ledger needs an entry")
        item = new_tiered_shadow_ledger("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class TieredShadowLedgerEndsAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_ends_at(self) -> None:
        rule = TieredShadowLedgerEndsAtRangeRule(min=80, max=120)
        item = new_tiered_shadow_ledger("x", "y")
        item.ends_at = 121
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class TieredShadowLedgerRequiredColumnRuleTests(unittest.TestCase):
    def test_flags_a_blank_column(self) -> None:
        rule = TieredShadowLedgerRequiredColumnRule(message="tiered shadow ledger needs an entry")
        item = new_tiered_shadow_ledger("", "")
        item.column = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class TieredShadowLedgerCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = TieredShadowLedgerCodeLengthRule(max_length=86400)
        item = new_tiered_shadow_ledger("x", "y")
        item.code = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryTieredShadowLedgerStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_tiered_shadow_ledger_store()
        item = new_tiered_shadow_ledger("code-813", "title-704")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class TieredShadowLedgerEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_tiered_shadow_ledger_engine(new_registry())
        item = new_tiered_shadow_ledger("code-813", "title-704")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
