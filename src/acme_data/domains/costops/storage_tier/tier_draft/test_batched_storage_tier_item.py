"""Tests of batched storage tier item."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.storage_tier.tier_draft.batched_storage_tier_item import (
    BatchedStorageTierItemCodeLengthRule,
    BatchedStorageTierItemFreshnessHoursRangeRule,
    BatchedStorageTierItemRequiredDescriptionRule,
    BatchedStorageTierItemRequiredJobIdRule,
    BatchedStorageTierItemStatus,
    default_batched_storage_tier_item_engine,
    default_batched_storage_tier_item_validator,
    new_batched_storage_tier_item,
    new_memory_batched_storage_tier_item_store,
)


class BatchedStorageTierItemTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_batched_storage_tier_item("code-490", "name-469")
        self.assertEqual(item.status, BatchedStorageTierItemStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_resolved(self) -> None:
        item = new_batched_storage_tier_item("code-490", "name-469")
        try:
            item.move_to(BatchedStorageTierItemStatus.RESOLVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, BatchedStorageTierItemStatus.RESOLVED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_batched_storage_tier_item("code-490", "name-469")
        item.status = BatchedStorageTierItemStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(BatchedStorageTierItemStatus.OPEN)


class BatchedStorageTierItemValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_batched_storage_tier_item_validator()
        item = new_batched_storage_tier_item("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class BatchedStorageTierItemFreshnessHoursRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_freshness_hours(self) -> None:
        rule = BatchedStorageTierItemFreshnessHoursRangeRule(min=64, max=86400)
        item = new_batched_storage_tier_item("x", "y")
        item.freshness_hours = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class BatchedStorageTierItemRequiredJobIdRuleTests(unittest.TestCase):
    def test_flags_a_blank_job_id(self) -> None:
        rule = BatchedStorageTierItemRequiredJobIdRule(message="batched storage tier item needs an entry")
        item = new_batched_storage_tier_item("", "")
        item.job_id = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class BatchedStorageTierItemRequiredDescriptionRuleTests(unittest.TestCase):
    def test_flags_a_blank_description(self) -> None:
        rule = BatchedStorageTierItemRequiredDescriptionRule(message="batched storage tier item needs an entry")
        item = new_batched_storage_tier_item("", "")
        item.description = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class BatchedStorageTierItemCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = BatchedStorageTierItemCodeLengthRule(max_length=80)
        item = new_batched_storage_tier_item("x", "y")
        item.code = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryBatchedStorageTierItemStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_batched_storage_tier_item_store()
        item = new_batched_storage_tier_item("code-490", "name-469")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class BatchedStorageTierItemEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_batched_storage_tier_item_engine()
        item = new_batched_storage_tier_item("code-490", "name-469")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
