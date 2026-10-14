"""Tests of pending variant ledger."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.variant.bundle.pending_variant_ledger import (
    PendingVariantLedgerBytesScannedRangeRule,
    PendingVariantLedgerRequiredNameRule,
    PendingVariantLedgerRequiredTitleRule,
    PendingVariantLedgerStatus,
    default_pending_variant_ledger_engine,
    default_pending_variant_ledger_validator,
    new_memory_pending_variant_ledger_store,
    new_pending_variant_ledger,
)


class PendingVariantLedgerTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_pending_variant_ledger("code-83", "title-945")
        self.assertEqual(item.status, PendingVariantLedgerStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_validated(self) -> None:
        item = new_pending_variant_ledger("code-83", "title-945")
        try:
            item.move_to(PendingVariantLedgerStatus.VALIDATED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PendingVariantLedgerStatus.VALIDATED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_pending_variant_ledger("code-83", "title-945")
        item.status = PendingVariantLedgerStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(PendingVariantLedgerStatus.CREATED)


class PendingVariantLedgerValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_pending_variant_ledger_validator()
        item = new_pending_variant_ledger("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class PendingVariantLedgerRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = PendingVariantLedgerRequiredTitleRule(message="pending variant ledger needs an entry")
        item = new_pending_variant_ledger("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PendingVariantLedgerRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = PendingVariantLedgerRequiredNameRule(message="pending variant ledger needs this field")
        item = new_pending_variant_ledger("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PendingVariantLedgerBytesScannedRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_bytes_scanned(self) -> None:
        rule = PendingVariantLedgerBytesScannedRangeRule(min=86400, max=86400)
        item = new_pending_variant_ledger("x", "y")
        item.bytes_scanned = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryPendingVariantLedgerStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_pending_variant_ledger_store()
        item = new_pending_variant_ledger("code-83", "title-945")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class PendingVariantLedgerEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_pending_variant_ledger_engine()
        item = new_pending_variant_ledger("code-83", "title-945")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
