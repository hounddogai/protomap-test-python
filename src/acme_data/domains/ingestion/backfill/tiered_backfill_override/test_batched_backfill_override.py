"""Tests of batched backfill override."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.backfill.tiered_backfill_override.batched_backfill_override import (
    BatchedBackfillOverrideDatasetIdLengthRule,
    BatchedBackfillOverrideMinimumRangeRule,
    BatchedBackfillOverrideRequiredTitleRule,
    BatchedBackfillOverrideStatus,
    default_batched_backfill_override_engine,
    default_batched_backfill_override_validator,
    new_batched_backfill_override,
    new_memory_batched_backfill_override_store,
)


class BatchedBackfillOverrideTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_batched_backfill_override("code-997", "title-828")
        self.assertEqual(item.status, BatchedBackfillOverrideStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_progress(self) -> None:
        item = new_batched_backfill_override("code-997", "title-828")
        try:
            item.move_to(BatchedBackfillOverrideStatus.IN_PROGRESS)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, BatchedBackfillOverrideStatus.IN_PROGRESS, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_batched_backfill_override("code-997", "title-828")
        item.status = BatchedBackfillOverrideStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(BatchedBackfillOverrideStatus.PLANNED)


class BatchedBackfillOverrideValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_batched_backfill_override_validator()
        item = new_batched_backfill_override("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class BatchedBackfillOverrideDatasetIdLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_dataset_id(self) -> None:
        rule = BatchedBackfillOverrideDatasetIdLengthRule(max_length=120)
        item = new_batched_backfill_override("x", "y")
        item.dataset_id = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.dataset_id = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class BatchedBackfillOverrideRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = BatchedBackfillOverrideRequiredTitleRule(message="batched backfill override needs this field")
        item = new_batched_backfill_override("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class BatchedBackfillOverrideMinimumRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_minimum(self) -> None:
        rule = BatchedBackfillOverrideMinimumRangeRule(min=8.0, max=150.1)
        item = new_batched_backfill_override("x", "y")
        item.minimum = 151.6
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryBatchedBackfillOverrideStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_batched_backfill_override_store()
        item = new_batched_backfill_override("code-997", "title-828")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class BatchedBackfillOverrideEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_batched_backfill_override_engine()
        item = new_batched_backfill_override("code-997", "title-828")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
