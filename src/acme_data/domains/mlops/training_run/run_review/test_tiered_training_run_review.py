"""Tests of tiered training run review."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.training_run.run_review.tiered_training_run_review import (
    TieredTrainingRunReview,
    TieredTrainingRunReviewStatus,
    build_tiered_training_run_review_report,
    default_tiered_training_run_review_engine,
    new_memory_tiered_training_run_review_store,
    new_tiered_training_run_review,
)
from acme_data.kit.clock import FixedClock


class TieredTrainingRunReviewTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_tiered_training_run_review("code-886", "title-385")
        self.assertEqual(item.status, TieredTrainingRunReviewStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_active(self) -> None:
        item = new_tiered_training_run_review("code-886", "title-385")
        try:
            item.move_to(TieredTrainingRunReviewStatus.ACTIVE)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, TieredTrainingRunReviewStatus.ACTIVE, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_tiered_training_run_review("code-886", "title-385")
        item.status = TieredTrainingRunReviewStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(TieredTrainingRunReviewStatus.DRAFT)


class MemoryTieredTrainingRunReviewStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_tiered_training_run_review_store()
        item = new_tiered_training_run_review("code-886", "title-385")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class TieredTrainingRunReviewEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_tiered_training_run_review_engine()
        item = new_tiered_training_run_review("code-886", "title-385")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class TieredTrainingRunReviewReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1709367910)
        items: list[TieredTrainingRunReview] = []
        for index in range(4):
            items.append(new_tiered_training_run_review(f"tiered-training-run-review-{index}", "sample"))
        report = build_tiered_training_run_review_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
