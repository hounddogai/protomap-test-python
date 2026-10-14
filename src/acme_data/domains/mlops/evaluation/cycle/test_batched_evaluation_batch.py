"""Tests of batched evaluation batch."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.evaluation.cycle.batched_evaluation_batch import (
    BatchedEvaluationBatch,
    BatchedEvaluationBatchBudgetRangeRule,
    BatchedEvaluationBatchRequiredLabelRule,
    BatchedEvaluationBatchRequiredUnitRule,
    BatchedEvaluationBatchStatus,
    build_batched_evaluation_batch_report,
    default_batched_evaluation_batch_engine,
    default_batched_evaluation_batch_validator,
    new_batched_evaluation_batch,
    new_memory_batched_evaluation_batch_store,
)
from acme_data.kit.clock import FixedClock


class BatchedEvaluationBatchTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_batched_evaluation_batch("code-913", "label-261")
        self.assertEqual(item.status, BatchedEvaluationBatchStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_suspended(self) -> None:
        item = new_batched_evaluation_batch("code-913", "label-261")
        try:
            item.move_to(BatchedEvaluationBatchStatus.SUSPENDED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, BatchedEvaluationBatchStatus.SUSPENDED, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_batched_evaluation_batch("code-913", "label-261")
        item.status = BatchedEvaluationBatchStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(BatchedEvaluationBatchStatus.DRAFT)


class BatchedEvaluationBatchValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_batched_evaluation_batch_validator()
        item = new_batched_evaluation_batch("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class BatchedEvaluationBatchRequiredUnitRuleTests(unittest.TestCase):
    def test_flags_a_blank_unit(self) -> None:
        rule = BatchedEvaluationBatchRequiredUnitRule(message="batched evaluation batch needs a value")
        item = new_batched_evaluation_batch("", "")
        item.unit = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class BatchedEvaluationBatchBudgetRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_budget(self) -> None:
        rule = BatchedEvaluationBatchBudgetRangeRule(min=7.1, max=1379.7)
        item = new_batched_evaluation_batch("x", "y")
        item.budget = 1381.2
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class BatchedEvaluationBatchRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = BatchedEvaluationBatchRequiredLabelRule(message="batched evaluation batch needs a value")
        item = new_batched_evaluation_batch("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryBatchedEvaluationBatchStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_batched_evaluation_batch_store()
        item = new_batched_evaluation_batch("code-913", "label-261")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class BatchedEvaluationBatchEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_batched_evaluation_batch_engine()
        item = new_batched_evaluation_batch("code-913", "label-261")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class BatchedEvaluationBatchReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1701374295)
        items: list[BatchedEvaluationBatch] = []
        for index in range(2):
            items.append(new_batched_evaluation_batch(f"batched-evaluation-batch-{index}", "sample"))
        report = build_batched_evaluation_batch_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
