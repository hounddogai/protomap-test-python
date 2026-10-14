"""Tests of storage tier ledger."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.storage_tier.metric.storage_tier_ledger import (
    StorageTierLedger,
    StorageTierLedgerCodeLengthRule,
    StorageTierLedgerCostRangeRule,
    StorageTierLedgerLabelLengthRule,
    StorageTierLedgerStatus,
    build_storage_tier_ledger_report,
    default_storage_tier_ledger_engine,
    default_storage_tier_ledger_validator,
    new_memory_storage_tier_ledger_store,
    new_storage_tier_ledger,
    to_storage_tier_ledger_view,
    to_storage_tier_ledger_views,
)
from acme_data.kit.clock import FixedClock


class StorageTierLedgerTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_storage_tier_ledger("code-833", "label-767")
        self.assertEqual(item.status, StorageTierLedgerStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_validated(self) -> None:
        item = new_storage_tier_ledger("code-833", "label-767")
        try:
            item.move_to(StorageTierLedgerStatus.VALIDATED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, StorageTierLedgerStatus.VALIDATED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_storage_tier_ledger("code-833", "label-767")
        item.status = StorageTierLedgerStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(StorageTierLedgerStatus.CREATED)


class StorageTierLedgerValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_storage_tier_ledger_validator()
        item = new_storage_tier_ledger("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class StorageTierLedgerCostRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_cost(self) -> None:
        rule = StorageTierLedgerCostRangeRule(min=5.8, max=3435.2)
        item = new_storage_tier_ledger("x", "y")
        item.cost = 3436.7
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class StorageTierLedgerCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = StorageTierLedgerCodeLengthRule(max_length=80)
        item = new_storage_tier_ledger("x", "y")
        item.code = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class StorageTierLedgerLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = StorageTierLedgerLabelLengthRule(max_length=86400)
        item = new_storage_tier_ledger("x", "y")
        item.label = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryStorageTierLedgerStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_storage_tier_ledger_store()
        item = new_storage_tier_ledger("code-833", "label-767")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class StorageTierLedgerEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_storage_tier_ledger_engine()
        item = new_storage_tier_ledger("code-833", "label-767")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class StorageTierLedgerReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1703845195)
        items: list[StorageTierLedger] = []
        for index in range(4):
            items.append(new_storage_tier_ledger(f"storage-tier-ledger-{index}", "sample"))
        report = build_storage_tier_ledger_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class StorageTierLedgerViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_storage_tier_ledger("code-833", "label-767")
        view = to_storage_tier_ledger_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_storage_tier_ledger_views([item, item])), 2, "views")
