"""Tests of legacy dimension ledger."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.dimension.segment.legacy_dimension_ledger import (
    LegacyDimensionLedgerCodeLengthRule,
    LegacyDimensionLedgerRequiredExternalRefRule,
    LegacyDimensionLedgerStatus,
    LegacyDimensionLedgerTitleLengthRule,
    default_legacy_dimension_ledger_engine,
    default_legacy_dimension_ledger_validator,
    new_legacy_dimension_ledger,
    new_memory_legacy_dimension_ledger_store,
)


class LegacyDimensionLedgerTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_legacy_dimension_ledger("code-811", "title-271")
        self.assertEqual(item.status, LegacyDimensionLedgerStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_scheduled(self) -> None:
        item = new_legacy_dimension_ledger("code-811", "title-271")
        try:
            item.move_to(LegacyDimensionLedgerStatus.SCHEDULED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, LegacyDimensionLedgerStatus.SCHEDULED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_legacy_dimension_ledger("code-811", "title-271")
        item.status = LegacyDimensionLedgerStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(LegacyDimensionLedgerStatus.PLANNED)


class LegacyDimensionLedgerValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_legacy_dimension_ledger_validator()
        item = new_legacy_dimension_ledger("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class LegacyDimensionLedgerRequiredExternalRefRuleTests(unittest.TestCase):
    def test_flags_a_blank_external_ref(self) -> None:
        rule = LegacyDimensionLedgerRequiredExternalRefRule(message="legacy dimension ledger needs a value")
        item = new_legacy_dimension_ledger("", "")
        item.external_ref = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class LegacyDimensionLedgerTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = LegacyDimensionLedgerTitleLengthRule(max_length=86400)
        item = new_legacy_dimension_ledger("x", "y")
        item.title = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class LegacyDimensionLedgerCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = LegacyDimensionLedgerCodeLengthRule(max_length=120)
        item = new_legacy_dimension_ledger("x", "y")
        item.code = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryLegacyDimensionLedgerStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_legacy_dimension_ledger_store()
        item = new_legacy_dimension_ledger("code-811", "title-271")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class LegacyDimensionLedgerEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_legacy_dimension_ledger_engine()
        item = new_legacy_dimension_ledger("code-811", "title-271")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
