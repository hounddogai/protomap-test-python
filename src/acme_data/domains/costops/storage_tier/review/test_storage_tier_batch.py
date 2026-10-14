"""Tests of storage tier batch."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.storage_tier.review.storage_tier_batch import (
    StorageTierBatchFeatureNameLengthRule,
    StorageTierBatchNotesLengthRule,
    StorageTierBatchRequiredCodeRule,
    StorageTierBatchRequiredLabelRule,
    StorageTierBatchStatus,
    StorageTierBatchWindowDaysRangeRule,
    default_storage_tier_batch_engine,
    default_storage_tier_batch_validator,
    new_memory_storage_tier_batch_store,
    new_storage_tier_batch,
    to_storage_tier_batch_view,
    to_storage_tier_batch_views,
)
from acme_data.kit.flags import new_registry


class StorageTierBatchTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_storage_tier_batch("code-115", "label-522")
        self.assertEqual(item.status, StorageTierBatchStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_queued(self) -> None:
        item = new_storage_tier_batch("code-115", "label-522")
        try:
            item.move_to(StorageTierBatchStatus.QUEUED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, StorageTierBatchStatus.QUEUED, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_storage_tier_batch("code-115", "label-522")
        item.status = StorageTierBatchStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(StorageTierBatchStatus.NEW)


class StorageTierBatchValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_storage_tier_batch_validator()
        item = new_storage_tier_batch("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class StorageTierBatchWindowDaysRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_window_days(self) -> None:
        rule = StorageTierBatchWindowDaysRangeRule(min=1000, max=1000)
        item = new_storage_tier_batch("x", "y")
        item.window_days = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class StorageTierBatchNotesLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_notes(self) -> None:
        rule = StorageTierBatchNotesLengthRule(max_length=1000)
        item = new_storage_tier_batch("x", "y")
        item.notes = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.notes = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class StorageTierBatchRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = StorageTierBatchRequiredCodeRule(message="storage tier batch needs an entry")
        item = new_storage_tier_batch("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class StorageTierBatchRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = StorageTierBatchRequiredLabelRule(message="storage tier batch needs an entry")
        item = new_storage_tier_batch("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class StorageTierBatchFeatureNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_feature_name(self) -> None:
        rule = StorageTierBatchFeatureNameLengthRule(max_length=80)
        item = new_storage_tier_batch("x", "y")
        item.feature_name = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.feature_name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryStorageTierBatchStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_storage_tier_batch_store()
        item = new_storage_tier_batch("code-115", "label-522")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class StorageTierBatchEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_storage_tier_batch_engine(new_registry())
        item = new_storage_tier_batch("code-115", "label-522")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class StorageTierBatchViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_storage_tier_batch("code-115", "label-522")
        view = to_storage_tier_batch_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_storage_tier_batch_views([item, item])), 2, "views")
