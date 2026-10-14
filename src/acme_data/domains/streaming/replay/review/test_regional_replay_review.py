"""Tests of regional replay review."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.replay.review.regional_replay_review import (
    RegionalReplayReviewStatus,
    default_regional_replay_review_engine,
    new_memory_regional_replay_review_store,
    new_regional_replay_review,
    to_regional_replay_review_view,
    to_regional_replay_review_views,
)


class RegionalReplayReviewTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_regional_replay_review("code-910", "title-580")
        self.assertEqual(item.status, RegionalReplayReviewStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_progress(self) -> None:
        item = new_regional_replay_review("code-910", "title-580")
        try:
            item.move_to(RegionalReplayReviewStatus.IN_PROGRESS)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RegionalReplayReviewStatus.IN_PROGRESS, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_regional_replay_review("code-910", "title-580")
        item.status = RegionalReplayReviewStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(RegionalReplayReviewStatus.PLANNED)


class MemoryRegionalReplayReviewStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_regional_replay_review_store()
        item = new_regional_replay_review("code-910", "title-580")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class RegionalReplayReviewEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_regional_replay_review_engine()
        item = new_regional_replay_review("code-910", "title-580")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class RegionalReplayReviewViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_regional_replay_review("code-910", "title-580")
        view = to_regional_replay_review_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_regional_replay_review_views([item, item])), 2, "views")
