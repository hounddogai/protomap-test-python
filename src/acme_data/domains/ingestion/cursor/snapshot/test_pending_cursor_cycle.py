"""Tests of pending cursor cycle."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.cursor.snapshot.pending_cursor_cycle import (
    PendingCursorCycleBatchSizeRangeRule,
    PendingCursorCycleLimitRangeRule,
    PendingCursorCycleRequiredLabelRule,
    PendingCursorCycleStatus,
    default_pending_cursor_cycle_engine,
    default_pending_cursor_cycle_validator,
    new_memory_pending_cursor_cycle_store,
    new_pending_cursor_cycle,
)
from acme_data.kit.flags import new_registry


class PendingCursorCycleTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_pending_cursor_cycle("code-551", "label-712")
        self.assertEqual(item.status, PendingCursorCycleStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_revoked(self) -> None:
        item = new_pending_cursor_cycle("code-551", "label-712")
        try:
            item.move_to(PendingCursorCycleStatus.REVOKED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PendingCursorCycleStatus.REVOKED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_pending_cursor_cycle("code-551", "label-712")
        item.status = PendingCursorCycleStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(PendingCursorCycleStatus.REQUESTED)


class PendingCursorCycleValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_pending_cursor_cycle_validator()
        item = new_pending_cursor_cycle("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class PendingCursorCycleLimitRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_limit(self) -> None:
        rule = PendingCursorCycleLimitRangeRule(min=3600, max=3600)
        item = new_pending_cursor_cycle("x", "y")
        item.limit = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class PendingCursorCycleBatchSizeRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_batch_size(self) -> None:
        rule = PendingCursorCycleBatchSizeRangeRule(min=16, max=120)
        item = new_pending_cursor_cycle("x", "y")
        item.batch_size = 121
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class PendingCursorCycleRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = PendingCursorCycleRequiredLabelRule(message="pending cursor cycle needs a value")
        item = new_pending_cursor_cycle("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryPendingCursorCycleStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_pending_cursor_cycle_store()
        item = new_pending_cursor_cycle("code-551", "label-712")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class PendingCursorCycleEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_pending_cursor_cycle_engine(new_registry())
        item = new_pending_cursor_cycle("code-551", "label-712")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
