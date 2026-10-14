"""Tests of global purpose segment."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.purpose.rule.global_purpose_segment import (
    GlobalPurposeSegmentStatus,
    default_global_purpose_segment_engine,
    new_global_purpose_segment,
    new_memory_global_purpose_segment_store,
    to_global_purpose_segment_view,
    to_global_purpose_segment_views,
)


class GlobalPurposeSegmentTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_global_purpose_segment("code-966", "name-557")
        self.assertEqual(item.status, GlobalPurposeSegmentStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_scheduled(self) -> None:
        item = new_global_purpose_segment("code-966", "name-557")
        try:
            item.move_to(GlobalPurposeSegmentStatus.SCHEDULED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, GlobalPurposeSegmentStatus.SCHEDULED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_global_purpose_segment("code-966", "name-557")
        item.status = GlobalPurposeSegmentStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(GlobalPurposeSegmentStatus.PLANNED)


class MemoryGlobalPurposeSegmentStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_global_purpose_segment_store()
        item = new_global_purpose_segment("code-966", "name-557")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class GlobalPurposeSegmentEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_global_purpose_segment_engine()
        item = new_global_purpose_segment("code-966", "name-557")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class GlobalPurposeSegmentViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_global_purpose_segment("code-966", "name-557")
        view = to_global_purpose_segment_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_global_purpose_segment_views([item, item])), 2, "views")
