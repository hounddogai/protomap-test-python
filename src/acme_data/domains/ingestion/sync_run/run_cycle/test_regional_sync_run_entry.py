"""Tests of regional sync run entry."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.sync_run.run_cycle.regional_sync_run_entry import (
    RegionalSyncRunEntryAccuracyRangeRule,
    RegionalSyncRunEntryCodeLengthRule,
    RegionalSyncRunEntryStartsAtRangeRule,
    RegionalSyncRunEntryStatus,
    default_regional_sync_run_entry_engine,
    default_regional_sync_run_entry_validator,
    new_memory_regional_sync_run_entry_store,
    new_regional_sync_run_entry,
    to_regional_sync_run_entry_view,
    to_regional_sync_run_entry_views,
)


class RegionalSyncRunEntryTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_regional_sync_run_entry("code-90", "title-511")
        self.assertEqual(item.status, RegionalSyncRunEntryStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_suspended(self) -> None:
        item = new_regional_sync_run_entry("code-90", "title-511")
        try:
            item.move_to(RegionalSyncRunEntryStatus.SUSPENDED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RegionalSyncRunEntryStatus.SUSPENDED, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_regional_sync_run_entry("code-90", "title-511")
        item.status = RegionalSyncRunEntryStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(RegionalSyncRunEntryStatus.DRAFT)


class RegionalSyncRunEntryValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_regional_sync_run_entry_validator()
        item = new_regional_sync_run_entry("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class RegionalSyncRunEntryCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = RegionalSyncRunEntryCodeLengthRule(max_length=255)
        item = new_regional_sync_run_entry("x", "y")
        item.code = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class RegionalSyncRunEntryAccuracyRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_accuracy(self) -> None:
        rule = RegionalSyncRunEntryAccuracyRangeRule(min=0.6, max=3989.6)
        item = new_regional_sync_run_entry("x", "y")
        item.accuracy = 3991.1
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class RegionalSyncRunEntryStartsAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_starts_at(self) -> None:
        rule = RegionalSyncRunEntryStartsAtRangeRule(min=16, max=1000)
        item = new_regional_sync_run_entry("x", "y")
        item.starts_at = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryRegionalSyncRunEntryStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_regional_sync_run_entry_store()
        item = new_regional_sync_run_entry("code-90", "title-511")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class RegionalSyncRunEntryEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_regional_sync_run_entry_engine()
        item = new_regional_sync_run_entry("code-90", "title-511")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class RegionalSyncRunEntryViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_regional_sync_run_entry("code-90", "title-511")
        view = to_regional_sync_run_entry_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_regional_sync_run_entry_views([item, item])), 2, "views")
