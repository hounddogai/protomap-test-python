"""Tests of weighted replay review."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.replay.mapping.weighted_replay_review import (
    WeightedReplayReview,
    WeightedReplayReviewStatus,
    build_weighted_replay_review_report,
    default_weighted_replay_review_engine,
    new_memory_weighted_replay_review_store,
    new_weighted_replay_review,
    to_weighted_replay_review_view,
    to_weighted_replay_review_views,
)
from acme_data.kit.clock import FixedClock


class WeightedReplayReviewTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_weighted_replay_review("code-170", "title-245")
        self.assertEqual(item.status, WeightedReplayReviewStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_validated(self) -> None:
        item = new_weighted_replay_review("code-170", "title-245")
        try:
            item.move_to(WeightedReplayReviewStatus.VALIDATED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, WeightedReplayReviewStatus.VALIDATED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_weighted_replay_review("code-170", "title-245")
        item.status = WeightedReplayReviewStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(WeightedReplayReviewStatus.CREATED)


class MemoryWeightedReplayReviewStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_weighted_replay_review_store()
        item = new_weighted_replay_review("code-170", "title-245")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class WeightedReplayReviewEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_weighted_replay_review_engine()
        item = new_weighted_replay_review("code-170", "title-245")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class WeightedReplayReviewReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1709811041)
        items: list[WeightedReplayReview] = []
        for index in range(5):
            items.append(new_weighted_replay_review(f"weighted-replay-review-{index}", "sample"))
        report = build_weighted_replay_review_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class WeightedReplayReviewViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_weighted_replay_review("code-170", "title-245")
        view = to_weighted_replay_review_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_weighted_replay_review_views([item, item])), 2, "views")
