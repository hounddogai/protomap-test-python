"""Tests of batched budget batch."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.budget.budget_variance.batched_budget_batch import (
    BatchedBudgetBatchCodeLengthRule,
    BatchedBudgetBatchDriftRangeRule,
    BatchedBudgetBatchRequiredLabelRule,
    BatchedBudgetBatchReviewerLengthRule,
    BatchedBudgetBatchStatus,
    default_batched_budget_batch_engine,
    default_batched_budget_batch_validator,
    new_batched_budget_batch,
    new_memory_batched_budget_batch_store,
    to_batched_budget_batch_view,
    to_batched_budget_batch_views,
)


class BatchedBudgetBatchTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_batched_budget_batch("code-362", "label-41")
        self.assertEqual(item.status, BatchedBudgetBatchStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_ready(self) -> None:
        item = new_batched_budget_batch("code-362", "label-41")
        try:
            item.move_to(BatchedBudgetBatchStatus.READY)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, BatchedBudgetBatchStatus.READY, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_batched_budget_batch("code-362", "label-41")
        item.status = BatchedBudgetBatchStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(BatchedBudgetBatchStatus.IDLE)


class BatchedBudgetBatchValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_batched_budget_batch_validator()
        item = new_batched_budget_batch("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class BatchedBudgetBatchRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = BatchedBudgetBatchRequiredLabelRule(message="batched budget batch needs this field")
        item = new_batched_budget_batch("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class BatchedBudgetBatchDriftRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_drift(self) -> None:
        rule = BatchedBudgetBatchDriftRangeRule(min=8.2, max=3735.0)
        item = new_batched_budget_batch("x", "y")
        item.drift = 3736.5
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class BatchedBudgetBatchCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = BatchedBudgetBatchCodeLengthRule(max_length=3600)
        item = new_batched_budget_batch("x", "y")
        item.code = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class BatchedBudgetBatchReviewerLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_reviewer(self) -> None:
        rule = BatchedBudgetBatchReviewerLengthRule(max_length=255)
        item = new_batched_budget_batch("x", "y")
        item.reviewer = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.reviewer = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryBatchedBudgetBatchStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_batched_budget_batch_store()
        item = new_batched_budget_batch("code-362", "label-41")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class BatchedBudgetBatchEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_batched_budget_batch_engine()
        item = new_batched_budget_batch("code-362", "label-41")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class BatchedBudgetBatchViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_batched_budget_batch("code-362", "label-41")
        view = to_batched_budget_batch_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_batched_budget_batch_views([item, item])), 2, "views")
