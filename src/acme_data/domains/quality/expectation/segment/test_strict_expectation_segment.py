"""Tests of strict expectation segment."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.expectation.segment.strict_expectation_segment import (
    StrictExpectationSegmentStatus,
    default_strict_expectation_segment_engine,
    new_memory_strict_expectation_segment_store,
    new_strict_expectation_segment,
    to_strict_expectation_segment_view,
    to_strict_expectation_segment_views,
)
from acme_data.kit.flags import new_registry


class StrictExpectationSegmentTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_strict_expectation_segment("code-746", "title-96")
        self.assertEqual(item.status, StrictExpectationSegmentStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_reopened(self) -> None:
        item = new_strict_expectation_segment("code-746", "title-96")
        try:
            item.move_to(StrictExpectationSegmentStatus.REOPENED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, StrictExpectationSegmentStatus.REOPENED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_strict_expectation_segment("code-746", "title-96")
        item.status = StrictExpectationSegmentStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(StrictExpectationSegmentStatus.OPEN)


class MemoryStrictExpectationSegmentStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_strict_expectation_segment_store()
        item = new_strict_expectation_segment("code-746", "title-96")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class StrictExpectationSegmentEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_strict_expectation_segment_engine(new_registry())
        item = new_strict_expectation_segment("code-746", "title-96")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class StrictExpectationSegmentViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_strict_expectation_segment("code-746", "title-96")
        view = to_strict_expectation_segment_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_strict_expectation_segment_views([item, item])), 2, "views")
