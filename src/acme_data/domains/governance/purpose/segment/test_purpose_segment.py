"""Tests of purpose segment."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.purpose.segment.purpose_segment import (
    PurposeSegmentStatus,
    default_purpose_segment_engine,
    new_memory_purpose_segment_store,
    new_purpose_segment,
    to_purpose_segment_view,
    to_purpose_segment_views,
)


class PurposeSegmentTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_purpose_segment("code-315", "label-620")
        self.assertEqual(item.status, PurposeSegmentStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_reopened(self) -> None:
        item = new_purpose_segment("code-315", "label-620")
        try:
            item.move_to(PurposeSegmentStatus.REOPENED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PurposeSegmentStatus.REOPENED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_purpose_segment("code-315", "label-620")
        item.status = PurposeSegmentStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(PurposeSegmentStatus.OPEN)


class MemoryPurposeSegmentStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_purpose_segment_store()
        item = new_purpose_segment("code-315", "label-620")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class PurposeSegmentEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_purpose_segment_engine()
        item = new_purpose_segment("code-315", "label-620")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class PurposeSegmentViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_purpose_segment("code-315", "label-620")
        view = to_purpose_segment_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_purpose_segment_views([item, item])), 2, "views")
