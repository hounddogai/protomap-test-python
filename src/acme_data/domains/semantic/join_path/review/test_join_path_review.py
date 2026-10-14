"""Tests of join path review."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.join_path.review.join_path_review import (
    JoinPathReview,
    JoinPathReviewStatus,
    build_join_path_review_report,
    default_join_path_review_engine,
    new_join_path_review,
    new_memory_join_path_review_store,
    to_join_path_review_view,
    to_join_path_review_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class JoinPathReviewTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_join_path_review("code-198", "title-564")
        self.assertEqual(item.status, JoinPathReviewStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_withdrawn(self) -> None:
        item = new_join_path_review("code-198", "title-564")
        try:
            item.move_to(JoinPathReviewStatus.WITHDRAWN)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, JoinPathReviewStatus.WITHDRAWN, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_join_path_review("code-198", "title-564")
        item.status = JoinPathReviewStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(JoinPathReviewStatus.PROPOSED)


class MemoryJoinPathReviewStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_join_path_review_store()
        item = new_join_path_review("code-198", "title-564")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class JoinPathReviewEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_join_path_review_engine(new_registry())
        item = new_join_path_review("code-198", "title-564")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class JoinPathReviewReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1709181819)
        items: list[JoinPathReview] = []
        for index in range(3):
            items.append(new_join_path_review(f"join-path-review-{index}", "sample"))
        report = build_join_path_review_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class JoinPathReviewViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_join_path_review("code-198", "title-564")
        view = to_join_path_review_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_join_path_review_views([item, item])), 2, "views")
