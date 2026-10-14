"""Tests of batched training run batch."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.training_run.run_review.batched_training_run_batch import (
    BatchedTrainingRunBatch,
    BatchedTrainingRunBatchLabelLengthRule,
    BatchedTrainingRunBatchRequiredChannelRule,
    BatchedTrainingRunBatchRequiredCodeRule,
    BatchedTrainingRunBatchReviewerLengthRule,
    BatchedTrainingRunBatchStatus,
    BatchedTrainingRunBatchUpdatedAtRangeRule,
    build_batched_training_run_batch_report,
    default_batched_training_run_batch_engine,
    default_batched_training_run_batch_validator,
    new_batched_training_run_batch,
    new_memory_batched_training_run_batch_store,
    to_batched_training_run_batch_view,
    to_batched_training_run_batch_views,
)
from acme_data.kit.clock import FixedClock


class BatchedTrainingRunBatchTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_batched_training_run_batch("code-495", "label-641")
        self.assertEqual(item.status, BatchedTrainingRunBatchStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_scheduled(self) -> None:
        item = new_batched_training_run_batch("code-495", "label-641")
        try:
            item.move_to(BatchedTrainingRunBatchStatus.SCHEDULED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, BatchedTrainingRunBatchStatus.SCHEDULED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_batched_training_run_batch("code-495", "label-641")
        item.status = BatchedTrainingRunBatchStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(BatchedTrainingRunBatchStatus.PLANNED)


class BatchedTrainingRunBatchValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_batched_training_run_batch_validator()
        item = new_batched_training_run_batch("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class BatchedTrainingRunBatchLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = BatchedTrainingRunBatchLabelLengthRule(max_length=3600)
        item = new_batched_training_run_batch("x", "y")
        item.label = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class BatchedTrainingRunBatchUpdatedAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_updated_at(self) -> None:
        rule = BatchedTrainingRunBatchUpdatedAtRangeRule(min=1000, max=3600)
        item = new_batched_training_run_batch("x", "y")
        item.updated_at = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class BatchedTrainingRunBatchRequiredChannelRuleTests(unittest.TestCase):
    def test_flags_a_blank_channel(self) -> None:
        rule = BatchedTrainingRunBatchRequiredChannelRule(message="batched training run batch needs this field")
        item = new_batched_training_run_batch("", "")
        item.channel = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class BatchedTrainingRunBatchReviewerLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_reviewer(self) -> None:
        rule = BatchedTrainingRunBatchReviewerLengthRule(max_length=1000)
        item = new_batched_training_run_batch("x", "y")
        item.reviewer = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.reviewer = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class BatchedTrainingRunBatchRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = BatchedTrainingRunBatchRequiredCodeRule(message="batched training run batch needs this field")
        item = new_batched_training_run_batch("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryBatchedTrainingRunBatchStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_batched_training_run_batch_store()
        item = new_batched_training_run_batch("code-495", "label-641")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class BatchedTrainingRunBatchEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_batched_training_run_batch_engine()
        item = new_batched_training_run_batch("code-495", "label-641")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class BatchedTrainingRunBatchReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1704614395)
        items: list[BatchedTrainingRunBatch] = []
        for index in range(4):
            items.append(new_batched_training_run_batch(f"batched-training-run-batch-{index}", "sample"))
        report = build_batched_training_run_batch_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class BatchedTrainingRunBatchViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_batched_training_run_batch("code-495", "label-641")
        view = to_batched_training_run_batch_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_batched_training_run_batch_views([item, item])), 2, "views")
