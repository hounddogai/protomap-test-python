"""Tests of batched backfill variance."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.backfill.claim.batched_backfill_variance import (
    BatchedBackfillVarianceStatus,
    default_batched_backfill_variance_engine,
    new_batched_backfill_variance,
    to_batched_backfill_variance_view,
    to_batched_backfill_variance_views,
)
from acme_data.kit.flags import new_registry


class BatchedBackfillVarianceTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_batched_backfill_variance("code-905", "name-149")
        self.assertEqual(item.status, BatchedBackfillVarianceStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_scheduled(self) -> None:
        item = new_batched_backfill_variance("code-905", "name-149")
        try:
            item.move_to(BatchedBackfillVarianceStatus.SCHEDULED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, BatchedBackfillVarianceStatus.SCHEDULED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_batched_backfill_variance("code-905", "name-149")
        item.status = BatchedBackfillVarianceStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(BatchedBackfillVarianceStatus.PLANNED)


class BatchedBackfillVarianceEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_batched_backfill_variance_engine(new_registry())
        item = new_batched_backfill_variance("code-905", "name-149")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class BatchedBackfillVarianceViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_batched_backfill_variance("code-905", "name-149")
        view = to_batched_backfill_variance_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_batched_backfill_variance_views([item, item])), 2, "views")
