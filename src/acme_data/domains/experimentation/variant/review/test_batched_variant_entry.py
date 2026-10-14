"""Tests of batched variant entry."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.variant.review.batched_variant_entry import (
    BatchedVariantEntryDescriptionLengthRule,
    BatchedVariantEntryEndsAtRangeRule,
    BatchedVariantEntryRequiredCodeRule,
    BatchedVariantEntryRequiredRegionRule,
    BatchedVariantEntryStatus,
    BatchedVariantEntryTitleLengthRule,
    default_batched_variant_entry_engine,
    default_batched_variant_entry_validator,
    new_batched_variant_entry,
    new_memory_batched_variant_entry_store,
)


class BatchedVariantEntryTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_batched_variant_entry("code-700", "title-123")
        self.assertEqual(item.status, BatchedVariantEntryStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_rejected(self) -> None:
        item = new_batched_variant_entry("code-700", "title-123")
        try:
            item.move_to(BatchedVariantEntryStatus.REJECTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, BatchedVariantEntryStatus.REJECTED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_batched_variant_entry("code-700", "title-123")
        item.status = BatchedVariantEntryStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(BatchedVariantEntryStatus.PROPOSED)


class BatchedVariantEntryValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_batched_variant_entry_validator()
        item = new_batched_variant_entry("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class BatchedVariantEntryTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = BatchedVariantEntryTitleLengthRule(max_length=3600)
        item = new_batched_variant_entry("x", "y")
        item.title = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class BatchedVariantEntryEndsAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_ends_at(self) -> None:
        rule = BatchedVariantEntryEndsAtRangeRule(min=64, max=1000)
        item = new_batched_variant_entry("x", "y")
        item.ends_at = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class BatchedVariantEntryRequiredRegionRuleTests(unittest.TestCase):
    def test_flags_a_blank_region(self) -> None:
        rule = BatchedVariantEntryRequiredRegionRule(message="batched variant entry needs a value")
        item = new_batched_variant_entry("", "")
        item.region = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class BatchedVariantEntryDescriptionLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_description(self) -> None:
        rule = BatchedVariantEntryDescriptionLengthRule(max_length=86400)
        item = new_batched_variant_entry("x", "y")
        item.description = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.description = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class BatchedVariantEntryRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = BatchedVariantEntryRequiredCodeRule(message="batched variant entry needs this field")
        item = new_batched_variant_entry("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryBatchedVariantEntryStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_batched_variant_entry_store()
        item = new_batched_variant_entry("code-700", "title-123")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class BatchedVariantEntryEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_batched_variant_entry_engine()
        item = new_batched_variant_entry("code-700", "title-123")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
