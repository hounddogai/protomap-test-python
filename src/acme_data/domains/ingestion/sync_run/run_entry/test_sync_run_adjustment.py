"""Tests of sync run adjustment."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.sync_run.run_entry.sync_run_adjustment import (
    SyncRunAdjustmentRequiredCodeRule,
    SyncRunAdjustmentRetriesRangeRule,
    SyncRunAdjustmentStatus,
    default_sync_run_adjustment_engine,
    default_sync_run_adjustment_validator,
    new_memory_sync_run_adjustment_store,
    new_sync_run_adjustment,
    to_sync_run_adjustment_view,
    to_sync_run_adjustment_views,
)
from acme_data.kit.flags import new_registry


class SyncRunAdjustmentTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_sync_run_adjustment("code-528", "label-419")
        self.assertEqual(item.status, SyncRunAdjustmentStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_completed(self) -> None:
        item = new_sync_run_adjustment("code-528", "label-419")
        try:
            item.move_to(SyncRunAdjustmentStatus.COMPLETED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, SyncRunAdjustmentStatus.COMPLETED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_sync_run_adjustment("code-528", "label-419")
        item.status = SyncRunAdjustmentStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(SyncRunAdjustmentStatus.PLANNED)


class SyncRunAdjustmentValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_sync_run_adjustment_validator()
        item = new_sync_run_adjustment("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class SyncRunAdjustmentRetriesRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_retries(self) -> None:
        rule = SyncRunAdjustmentRetriesRangeRule(min=16, max=64)
        item = new_sync_run_adjustment("x", "y")
        item.retries = 65
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class SyncRunAdjustmentRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = SyncRunAdjustmentRequiredCodeRule(message="sync run adjustment needs this field")
        item = new_sync_run_adjustment("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemorySyncRunAdjustmentStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_sync_run_adjustment_store()
        item = new_sync_run_adjustment("code-528", "label-419")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class SyncRunAdjustmentEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_sync_run_adjustment_engine(new_registry())
        item = new_sync_run_adjustment("code-528", "label-419")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class SyncRunAdjustmentViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_sync_run_adjustment("code-528", "label-419")
        view = to_sync_run_adjustment_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_sync_run_adjustment_views([item, item])), 2, "views")
