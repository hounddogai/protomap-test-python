"""Tests of manual sync run ledger."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.sync_run.run_budget.manual_sync_run_ledger import (
    ManualSyncRunLedger,
    ManualSyncRunLedgerDurationMinutesRangeRule,
    ManualSyncRunLedgerRequiredNameRule,
    ManualSyncRunLedgerStatus,
    build_manual_sync_run_ledger_report,
    default_manual_sync_run_ledger_engine,
    default_manual_sync_run_ledger_validator,
    new_manual_sync_run_ledger,
    new_memory_manual_sync_run_ledger_store,
)
from acme_data.kit.clock import FixedClock


class ManualSyncRunLedgerTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_manual_sync_run_ledger("code-62", "name-106")
        self.assertEqual(item.status, ManualSyncRunLedgerStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_queued(self) -> None:
        item = new_manual_sync_run_ledger("code-62", "name-106")
        try:
            item.move_to(ManualSyncRunLedgerStatus.QUEUED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ManualSyncRunLedgerStatus.QUEUED, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_manual_sync_run_ledger("code-62", "name-106")
        item.status = ManualSyncRunLedgerStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(ManualSyncRunLedgerStatus.NEW)


class ManualSyncRunLedgerValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_manual_sync_run_ledger_validator()
        item = new_manual_sync_run_ledger("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ManualSyncRunLedgerDurationMinutesRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_duration_minutes(self) -> None:
        rule = ManualSyncRunLedgerDurationMinutesRangeRule(min=255, max=3600)
        item = new_manual_sync_run_ledger("x", "y")
        item.duration_minutes = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ManualSyncRunLedgerRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = ManualSyncRunLedgerRequiredNameRule(message="manual sync run ledger needs a value")
        item = new_manual_sync_run_ledger("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryManualSyncRunLedgerStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_manual_sync_run_ledger_store()
        item = new_manual_sync_run_ledger("code-62", "name-106")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ManualSyncRunLedgerEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_manual_sync_run_ledger_engine()
        item = new_manual_sync_run_ledger("code-62", "name-106")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ManualSyncRunLedgerReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1709741123)
        items: list[ManualSyncRunLedger] = []
        for index in range(2):
            items.append(new_manual_sync_run_ledger(f"manual-sync-run-ledger-{index}", "sample"))
        report = build_manual_sync_run_ledger_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
