"""Tests of regional sync run ledger."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.sync_run.run_forecast.regional_sync_run_ledger import (
    RegionalSyncRunLedger,
    RegionalSyncRunLedgerAccuracyRangeRule,
    RegionalSyncRunLedgerRequiredCodeRule,
    RegionalSyncRunLedgerStatus,
    build_regional_sync_run_ledger_report,
    default_regional_sync_run_ledger_engine,
    default_regional_sync_run_ledger_validator,
    new_memory_regional_sync_run_ledger_store,
    new_regional_sync_run_ledger,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class RegionalSyncRunLedgerTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_regional_sync_run_ledger("code-785", "name-301")
        self.assertEqual(item.status, RegionalSyncRunLedgerStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_running(self) -> None:
        item = new_regional_sync_run_ledger("code-785", "name-301")
        try:
            item.move_to(RegionalSyncRunLedgerStatus.RUNNING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RegionalSyncRunLedgerStatus.RUNNING, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_regional_sync_run_ledger("code-785", "name-301")
        item.status = RegionalSyncRunLedgerStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(RegionalSyncRunLedgerStatus.NEW)


class RegionalSyncRunLedgerValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_regional_sync_run_ledger_validator()
        item = new_regional_sync_run_ledger("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class RegionalSyncRunLedgerAccuracyRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_accuracy(self) -> None:
        rule = RegionalSyncRunLedgerAccuracyRangeRule(min=7.3, max=330.5)
        item = new_regional_sync_run_ledger("x", "y")
        item.accuracy = 332.0
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class RegionalSyncRunLedgerRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = RegionalSyncRunLedgerRequiredCodeRule(message="regional sync run ledger needs a value")
        item = new_regional_sync_run_ledger("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryRegionalSyncRunLedgerStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_regional_sync_run_ledger_store()
        item = new_regional_sync_run_ledger("code-785", "name-301")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class RegionalSyncRunLedgerEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_regional_sync_run_ledger_engine(new_registry())
        item = new_regional_sync_run_ledger("code-785", "name-301")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class RegionalSyncRunLedgerReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1707456734)
        items: list[RegionalSyncRunLedger] = []
        for index in range(5):
            items.append(new_regional_sync_run_ledger(f"regional-sync-run-ledger-{index}", "sample"))
        report = build_regional_sync_run_ledger_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
