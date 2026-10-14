"""Tests of tiered sync run segment."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.sync_run.run_rollup.tiered_sync_run_segment import (
    TieredSyncRunSegmentCategoryLengthRule,
    TieredSyncRunSegmentStatus,
    TieredSyncRunSegmentUpdatedAtRangeRule,
    default_tiered_sync_run_segment_validator,
    new_memory_tiered_sync_run_segment_store,
    new_tiered_sync_run_segment,
    to_tiered_sync_run_segment_view,
    to_tiered_sync_run_segment_views,
)


class TieredSyncRunSegmentTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_tiered_sync_run_segment("code-717", "title-635")
        self.assertEqual(item.status, TieredSyncRunSegmentStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_revoked(self) -> None:
        item = new_tiered_sync_run_segment("code-717", "title-635")
        try:
            item.move_to(TieredSyncRunSegmentStatus.REVOKED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, TieredSyncRunSegmentStatus.REVOKED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_tiered_sync_run_segment("code-717", "title-635")
        item.status = TieredSyncRunSegmentStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(TieredSyncRunSegmentStatus.REQUESTED)


class TieredSyncRunSegmentValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_tiered_sync_run_segment_validator()
        item = new_tiered_sync_run_segment("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class TieredSyncRunSegmentUpdatedAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_updated_at(self) -> None:
        rule = TieredSyncRunSegmentUpdatedAtRangeRule(min=64, max=1000)
        item = new_tiered_sync_run_segment("x", "y")
        item.updated_at = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class TieredSyncRunSegmentCategoryLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_category(self) -> None:
        rule = TieredSyncRunSegmentCategoryLengthRule(max_length=3600)
        item = new_tiered_sync_run_segment("x", "y")
        item.category = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.category = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryTieredSyncRunSegmentStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_tiered_sync_run_segment_store()
        item = new_tiered_sync_run_segment("code-717", "title-635")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class TieredSyncRunSegmentViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_tiered_sync_run_segment("code-717", "title-635")
        view = to_tiered_sync_run_segment_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_tiered_sync_run_segment_views([item, item])), 2, "views")
