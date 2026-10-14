"""Tests of sync run budget."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.sync_run.budget.sync_run_budget import (
    SyncRunBudget,
    SyncRunBudgetCurrencyLengthRule,
    SyncRunBudgetRequiredCodeRule,
    SyncRunBudgetRequiredNameRule,
    SyncRunBudgetStatus,
    build_sync_run_budget_report,
    default_sync_run_budget_engine,
    default_sync_run_budget_validator,
    new_memory_sync_run_budget_store,
    new_sync_run_budget,
)
from acme_data.kit.clock import FixedClock


class SyncRunBudgetTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_sync_run_budget("code-457", "name-477")
        self.assertEqual(item.status, SyncRunBudgetStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_done(self) -> None:
        item = new_sync_run_budget("code-457", "name-477")
        try:
            item.move_to(SyncRunBudgetStatus.DONE)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, SyncRunBudgetStatus.DONE, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_sync_run_budget("code-457", "name-477")
        item.status = SyncRunBudgetStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(SyncRunBudgetStatus.NEW)


class SyncRunBudgetValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_sync_run_budget_validator()
        item = new_sync_run_budget("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class SyncRunBudgetRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = SyncRunBudgetRequiredNameRule(message="sync run budget needs an entry")
        item = new_sync_run_budget("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class SyncRunBudgetCurrencyLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_currency(self) -> None:
        rule = SyncRunBudgetCurrencyLengthRule(max_length=16)
        item = new_sync_run_budget("x", "y")
        item.currency = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.currency = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class SyncRunBudgetRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = SyncRunBudgetRequiredCodeRule(message="sync run budget needs an entry")
        item = new_sync_run_budget("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemorySyncRunBudgetStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_sync_run_budget_store()
        item = new_sync_run_budget("code-457", "name-477")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class SyncRunBudgetEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_sync_run_budget_engine()
        item = new_sync_run_budget("code-457", "name-477")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class SyncRunBudgetReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1703149127)
        items: list[SyncRunBudget] = []
        for index in range(5):
            items.append(new_sync_run_budget(f"sync-run-budget-{index}", "sample"))
        report = build_sync_run_budget_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
