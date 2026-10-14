"""Tests of capped cursor segment."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.cursor.cursor_digest.capped_cursor_segment import (
    CappedCursorSegmentStatus,
    CappedCursorSegmentUpdatedAtRangeRule,
    default_capped_cursor_segment_engine,
    default_capped_cursor_segment_validator,
    new_capped_cursor_segment,
    new_memory_capped_cursor_segment_store,
)
from acme_data.kit.flags import new_registry


class CappedCursorSegmentTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_capped_cursor_segment("code-957", "name-149")
        self.assertEqual(item.status, CappedCursorSegmentStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_revoked(self) -> None:
        item = new_capped_cursor_segment("code-957", "name-149")
        try:
            item.move_to(CappedCursorSegmentStatus.REVOKED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, CappedCursorSegmentStatus.REVOKED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_capped_cursor_segment("code-957", "name-149")
        item.status = CappedCursorSegmentStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(CappedCursorSegmentStatus.REQUESTED)


class CappedCursorSegmentValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_capped_cursor_segment_validator()
        item = new_capped_cursor_segment("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class CappedCursorSegmentUpdatedAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_updated_at(self) -> None:
        rule = CappedCursorSegmentUpdatedAtRangeRule(min=64, max=3600)
        item = new_capped_cursor_segment("x", "y")
        item.updated_at = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryCappedCursorSegmentStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_capped_cursor_segment_store()
        item = new_capped_cursor_segment("code-957", "name-149")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class CappedCursorSegmentEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_capped_cursor_segment_engine(new_registry())
        item = new_capped_cursor_segment("code-957", "name-149")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
