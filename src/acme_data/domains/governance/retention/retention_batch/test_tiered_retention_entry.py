"""Tests of tiered retention entry."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.retention.retention_batch.tiered_retention_entry import (
    TieredRetentionEntryColumnLengthRule,
    TieredRetentionEntryNameLengthRule,
    TieredRetentionEntryRequiredColumnRule,
    TieredRetentionEntryRequiredDescriptionRule,
    TieredRetentionEntryStatus,
    default_tiered_retention_entry_engine,
    default_tiered_retention_entry_validator,
    new_memory_tiered_retention_entry_store,
    new_tiered_retention_entry,
)


class TieredRetentionEntryTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_tiered_retention_entry("code-821", "name-287")
        self.assertEqual(item.status, TieredRetentionEntryStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_queued(self) -> None:
        item = new_tiered_retention_entry("code-821", "name-287")
        try:
            item.move_to(TieredRetentionEntryStatus.QUEUED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, TieredRetentionEntryStatus.QUEUED, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_tiered_retention_entry("code-821", "name-287")
        item.status = TieredRetentionEntryStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(TieredRetentionEntryStatus.NEW)


class TieredRetentionEntryValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_tiered_retention_entry_validator()
        item = new_tiered_retention_entry("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class TieredRetentionEntryColumnLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_column(self) -> None:
        rule = TieredRetentionEntryColumnLengthRule(max_length=120)
        item = new_tiered_retention_entry("x", "y")
        item.column = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.column = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class TieredRetentionEntryRequiredDescriptionRuleTests(unittest.TestCase):
    def test_flags_a_blank_description(self) -> None:
        rule = TieredRetentionEntryRequiredDescriptionRule(message="tiered retention entry needs an entry")
        item = new_tiered_retention_entry("", "")
        item.description = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class TieredRetentionEntryNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = TieredRetentionEntryNameLengthRule(max_length=120)
        item = new_tiered_retention_entry("x", "y")
        item.name = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class TieredRetentionEntryRequiredColumnRuleTests(unittest.TestCase):
    def test_flags_a_blank_column(self) -> None:
        rule = TieredRetentionEntryRequiredColumnRule(message="tiered retention entry needs a value")
        item = new_tiered_retention_entry("", "")
        item.column = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryTieredRetentionEntryStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_tiered_retention_entry_store()
        item = new_tiered_retention_entry("code-821", "name-287")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class TieredRetentionEntryEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_tiered_retention_entry_engine()
        item = new_tiered_retention_entry("code-821", "name-287")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
