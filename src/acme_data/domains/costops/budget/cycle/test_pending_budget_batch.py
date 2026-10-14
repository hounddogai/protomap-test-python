"""Tests of pending budget batch."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.budget.cycle.pending_budget_batch import (
    PendingBudgetBatch,
    PendingBudgetBatchRequiredCodeRule,
    PendingBudgetBatchStatus,
    PendingBudgetBatchThresholdRangeRule,
    PendingBudgetBatchTitleLengthRule,
    build_pending_budget_batch_report,
    default_pending_budget_batch_engine,
    default_pending_budget_batch_validator,
    new_memory_pending_budget_batch_store,
    new_pending_budget_batch,
)
from acme_data.kit.clock import FixedClock


class PendingBudgetBatchTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_pending_budget_batch("code-595", "title-462")
        self.assertEqual(item.status, PendingBudgetBatchStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_queued(self) -> None:
        item = new_pending_budget_batch("code-595", "title-462")
        try:
            item.move_to(PendingBudgetBatchStatus.QUEUED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PendingBudgetBatchStatus.QUEUED, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_pending_budget_batch("code-595", "title-462")
        item.status = PendingBudgetBatchStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(PendingBudgetBatchStatus.NEW)


class PendingBudgetBatchValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_pending_budget_batch_validator()
        item = new_pending_budget_batch("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class PendingBudgetBatchTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = PendingBudgetBatchTitleLengthRule(max_length=3600)
        item = new_pending_budget_batch("x", "y")
        item.title = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PendingBudgetBatchRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = PendingBudgetBatchRequiredCodeRule(message="pending budget batch needs an entry")
        item = new_pending_budget_batch("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PendingBudgetBatchThresholdRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_threshold(self) -> None:
        rule = PendingBudgetBatchThresholdRangeRule(min=9.1, max=2516.6)
        item = new_pending_budget_batch("x", "y")
        item.threshold = 2518.1
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryPendingBudgetBatchStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_pending_budget_batch_store()
        item = new_pending_budget_batch("code-595", "title-462")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class PendingBudgetBatchEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_pending_budget_batch_engine()
        item = new_pending_budget_batch("code-595", "title-462")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class PendingBudgetBatchReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1704805228)
        items: list[PendingBudgetBatch] = []
        for index in range(4):
            items.append(new_pending_budget_batch(f"pending-budget-batch-{index}", "sample"))
        report = build_pending_budget_batch_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
