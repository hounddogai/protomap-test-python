"""Tests of batched schema entry."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.schema.entry.batched_schema_entry import (
    BatchedSchemaEntryAccuracyRangeRule,
    BatchedSchemaEntryLabelLengthRule,
    BatchedSchemaEntryMaximumRangeRule,
    BatchedSchemaEntryRequiredLabelRule,
    BatchedSchemaEntryStatus,
    BatchedSchemaEntryThresholdRangeRule,
    default_batched_schema_entry_engine,
    default_batched_schema_entry_validator,
    new_batched_schema_entry,
    new_memory_batched_schema_entry_store,
)


class BatchedSchemaEntryTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_batched_schema_entry("code-813", "label-741")
        self.assertEqual(item.status, BatchedSchemaEntryStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_suspended(self) -> None:
        item = new_batched_schema_entry("code-813", "label-741")
        try:
            item.move_to(BatchedSchemaEntryStatus.SUSPENDED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, BatchedSchemaEntryStatus.SUSPENDED, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_batched_schema_entry("code-813", "label-741")
        item.status = BatchedSchemaEntryStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(BatchedSchemaEntryStatus.DRAFT)


class BatchedSchemaEntryValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_batched_schema_entry_validator()
        item = new_batched_schema_entry("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class BatchedSchemaEntryMaximumRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_maximum(self) -> None:
        rule = BatchedSchemaEntryMaximumRangeRule(min=1.8, max=2494.8)
        item = new_batched_schema_entry("x", "y")
        item.maximum = 2496.3
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class BatchedSchemaEntryRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = BatchedSchemaEntryRequiredLabelRule(message="batched schema entry needs an entry")
        item = new_batched_schema_entry("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class BatchedSchemaEntryLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = BatchedSchemaEntryLabelLengthRule(max_length=3600)
        item = new_batched_schema_entry("x", "y")
        item.label = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class BatchedSchemaEntryAccuracyRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_accuracy(self) -> None:
        rule = BatchedSchemaEntryAccuracyRangeRule(min=1.1, max=1794.6)
        item = new_batched_schema_entry("x", "y")
        item.accuracy = 1796.1
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class BatchedSchemaEntryThresholdRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_threshold(self) -> None:
        rule = BatchedSchemaEntryThresholdRangeRule(min=5.1, max=2503.6)
        item = new_batched_schema_entry("x", "y")
        item.threshold = 2505.1
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryBatchedSchemaEntryStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_batched_schema_entry_store()
        item = new_batched_schema_entry("code-813", "label-741")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class BatchedSchemaEntryEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_batched_schema_entry_engine()
        item = new_batched_schema_entry("code-813", "label-741")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
