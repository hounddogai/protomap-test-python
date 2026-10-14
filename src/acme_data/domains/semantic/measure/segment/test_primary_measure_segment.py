"""Tests of primary measure segment."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.measure.segment.primary_measure_segment import (
    PrimaryMeasureSegmentStatus,
    default_primary_measure_segment_engine,
    new_memory_primary_measure_segment_store,
    new_primary_measure_segment,
    to_primary_measure_segment_view,
    to_primary_measure_segment_views,
)
from acme_data.kit.flags import new_registry


class PrimaryMeasureSegmentTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_primary_measure_segment("code-977", "name-26")
        self.assertEqual(item.status, PrimaryMeasureSegmentStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_revoked(self) -> None:
        item = new_primary_measure_segment("code-977", "name-26")
        try:
            item.move_to(PrimaryMeasureSegmentStatus.REVOKED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PrimaryMeasureSegmentStatus.REVOKED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_primary_measure_segment("code-977", "name-26")
        item.status = PrimaryMeasureSegmentStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(PrimaryMeasureSegmentStatus.REQUESTED)


class MemoryPrimaryMeasureSegmentStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_primary_measure_segment_store()
        item = new_primary_measure_segment("code-977", "name-26")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class PrimaryMeasureSegmentEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_primary_measure_segment_engine(new_registry())
        item = new_primary_measure_segment("code-977", "name-26")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class PrimaryMeasureSegmentViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_primary_measure_segment("code-977", "name-26")
        view = to_primary_measure_segment_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_primary_measure_segment_views([item, item])), 2, "views")
