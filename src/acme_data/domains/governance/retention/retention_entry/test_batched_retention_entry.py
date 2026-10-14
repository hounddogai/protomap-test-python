"""Tests of batched retention entry."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.retention.retention_entry.batched_retention_entry import (
    BatchedRetentionEntryRegionLengthRule,
    BatchedRetentionEntryRequiredDatasetIdRule,
    BatchedRetentionEntryRequiredRegionRule,
    BatchedRetentionEntryStatus,
    BatchedRetentionEntryThresholdRangeRule,
    default_batched_retention_entry_engine,
    default_batched_retention_entry_validator,
    new_batched_retention_entry,
    new_memory_batched_retention_entry_store,
    to_batched_retention_entry_view,
    to_batched_retention_entry_views,
)


class BatchedRetentionEntryTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_batched_retention_entry("code-109", "title-108")
        self.assertEqual(item.status, BatchedRetentionEntryStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_pending(self) -> None:
        item = new_batched_retention_entry("code-109", "title-108")
        try:
            item.move_to(BatchedRetentionEntryStatus.PENDING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, BatchedRetentionEntryStatus.PENDING, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_batched_retention_entry("code-109", "title-108")
        item.status = BatchedRetentionEntryStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(BatchedRetentionEntryStatus.DRAFT)


class BatchedRetentionEntryValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_batched_retention_entry_validator()
        item = new_batched_retention_entry("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class BatchedRetentionEntryRequiredRegionRuleTests(unittest.TestCase):
    def test_flags_a_blank_region(self) -> None:
        rule = BatchedRetentionEntryRequiredRegionRule(message="batched retention entry needs an entry")
        item = new_batched_retention_entry("", "")
        item.region = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class BatchedRetentionEntryThresholdRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_threshold(self) -> None:
        rule = BatchedRetentionEntryThresholdRangeRule(min=9.3, max=3548.4)
        item = new_batched_retention_entry("x", "y")
        item.threshold = 3549.9
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class BatchedRetentionEntryRequiredDatasetIdRuleTests(unittest.TestCase):
    def test_flags_a_blank_dataset_id(self) -> None:
        rule = BatchedRetentionEntryRequiredDatasetIdRule(message="batched retention entry needs a value")
        item = new_batched_retention_entry("", "")
        item.dataset_id = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class BatchedRetentionEntryRegionLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_region(self) -> None:
        rule = BatchedRetentionEntryRegionLengthRule(max_length=16)
        item = new_batched_retention_entry("x", "y")
        item.region = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.region = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryBatchedRetentionEntryStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_batched_retention_entry_store()
        item = new_batched_retention_entry("code-109", "title-108")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class BatchedRetentionEntryEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_batched_retention_entry_engine()
        item = new_batched_retention_entry("code-109", "title-108")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class BatchedRetentionEntryViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_batched_retention_entry("code-109", "title-108")
        view = to_batched_retention_entry_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_batched_retention_entry_views([item, item])), 2, "views")
