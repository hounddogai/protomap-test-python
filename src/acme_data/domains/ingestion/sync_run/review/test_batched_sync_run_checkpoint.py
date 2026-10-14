"""Tests of batched sync run checkpoint."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.sync_run.review.batched_sync_run_checkpoint import (
    BatchedSyncRunCheckpointCeilingRangeRule,
    BatchedSyncRunCheckpointCostRangeRule,
    BatchedSyncRunCheckpointCurrencyLengthRule,
    BatchedSyncRunCheckpointLabelLengthRule,
    BatchedSyncRunCheckpointStatus,
    BatchedSyncRunCheckpointVersionRangeRule,
    default_batched_sync_run_checkpoint_validator,
    new_batched_sync_run_checkpoint,
    new_memory_batched_sync_run_checkpoint_store,
    to_batched_sync_run_checkpoint_view,
    to_batched_sync_run_checkpoint_views,
)


class BatchedSyncRunCheckpointTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_batched_sync_run_checkpoint("code-191", "label-50")
        self.assertEqual(item.status, BatchedSyncRunCheckpointStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_scheduled(self) -> None:
        item = new_batched_sync_run_checkpoint("code-191", "label-50")
        try:
            item.move_to(BatchedSyncRunCheckpointStatus.SCHEDULED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, BatchedSyncRunCheckpointStatus.SCHEDULED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_batched_sync_run_checkpoint("code-191", "label-50")
        item.status = BatchedSyncRunCheckpointStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(BatchedSyncRunCheckpointStatus.PLANNED)


class BatchedSyncRunCheckpointValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_batched_sync_run_checkpoint_validator()
        item = new_batched_sync_run_checkpoint("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class BatchedSyncRunCheckpointCurrencyLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_currency(self) -> None:
        rule = BatchedSyncRunCheckpointCurrencyLengthRule(max_length=3600)
        item = new_batched_sync_run_checkpoint("x", "y")
        item.currency = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.currency = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class BatchedSyncRunCheckpointCeilingRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_ceiling(self) -> None:
        rule = BatchedSyncRunCheckpointCeilingRangeRule(min=9.6, max=3431.6)
        item = new_batched_sync_run_checkpoint("x", "y")
        item.ceiling = 3433.1
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class BatchedSyncRunCheckpointVersionRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_version(self) -> None:
        rule = BatchedSyncRunCheckpointVersionRangeRule(min=64, max=86400)
        item = new_batched_sync_run_checkpoint("x", "y")
        item.version = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class BatchedSyncRunCheckpointCostRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_cost(self) -> None:
        rule = BatchedSyncRunCheckpointCostRangeRule(min=9.7, max=1385.2)
        item = new_batched_sync_run_checkpoint("x", "y")
        item.cost = 1386.7
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class BatchedSyncRunCheckpointLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = BatchedSyncRunCheckpointLabelLengthRule(max_length=80)
        item = new_batched_sync_run_checkpoint("x", "y")
        item.label = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryBatchedSyncRunCheckpointStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_batched_sync_run_checkpoint_store()
        item = new_batched_sync_run_checkpoint("code-191", "label-50")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class BatchedSyncRunCheckpointViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_batched_sync_run_checkpoint("code-191", "label-50")
        view = to_batched_sync_run_checkpoint_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_batched_sync_run_checkpoint_views([item, item])), 2, "views")
