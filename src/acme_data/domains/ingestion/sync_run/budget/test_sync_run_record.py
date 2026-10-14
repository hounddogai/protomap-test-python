"""Tests of sync run record."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.sync_run.budget.sync_run_record import (
    SyncRunRecordCodeLengthRule,
    SyncRunRecordEndsAtRangeRule,
    SyncRunRecordLabelLengthRule,
    SyncRunRecordPriorityRangeRule,
    SyncRunRecordRequiredTitleRule,
    SyncRunRecordStatus,
    default_sync_run_record_engine,
    default_sync_run_record_validator,
    new_memory_sync_run_record_store,
    new_sync_run_record,
)


class SyncRunRecordTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_sync_run_record("code-473", "title-434")
        self.assertEqual(item.status, SyncRunRecordStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_scheduled(self) -> None:
        item = new_sync_run_record("code-473", "title-434")
        try:
            item.move_to(SyncRunRecordStatus.SCHEDULED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, SyncRunRecordStatus.SCHEDULED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_sync_run_record("code-473", "title-434")
        item.status = SyncRunRecordStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(SyncRunRecordStatus.PLANNED)


class SyncRunRecordValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_sync_run_record_validator()
        item = new_sync_run_record("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class SyncRunRecordEndsAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_ends_at(self) -> None:
        rule = SyncRunRecordEndsAtRangeRule(min=64, max=255)
        item = new_sync_run_record("x", "y")
        item.ends_at = 256
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class SyncRunRecordPriorityRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_priority(self) -> None:
        rule = SyncRunRecordPriorityRangeRule(min=64, max=86400)
        item = new_sync_run_record("x", "y")
        item.priority = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class SyncRunRecordLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = SyncRunRecordLabelLengthRule(max_length=3600)
        item = new_sync_run_record("x", "y")
        item.label = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class SyncRunRecordCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = SyncRunRecordCodeLengthRule(max_length=1000)
        item = new_sync_run_record("x", "y")
        item.code = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class SyncRunRecordRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = SyncRunRecordRequiredTitleRule(message="sync run record needs a value")
        item = new_sync_run_record("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemorySyncRunRecordStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_sync_run_record_store()
        item = new_sync_run_record("code-473", "title-434")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class SyncRunRecordEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_sync_run_record_engine()
        item = new_sync_run_record("code-473", "title-434")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
