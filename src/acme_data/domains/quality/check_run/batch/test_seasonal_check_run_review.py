"""Tests of seasonal check run review."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.check_run.batch.seasonal_check_run_review import (
    SeasonalCheckRunReviewStatus,
    default_seasonal_check_run_review_engine,
    new_memory_seasonal_check_run_review_store,
    new_seasonal_check_run_review,
    to_seasonal_check_run_review_view,
    to_seasonal_check_run_review_views,
)
from acme_data.kit.flags import new_registry


class SeasonalCheckRunReviewTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_seasonal_check_run_review("code-977", "label-777")
        self.assertEqual(item.status, SeasonalCheckRunReviewStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_validated(self) -> None:
        item = new_seasonal_check_run_review("code-977", "label-777")
        try:
            item.move_to(SeasonalCheckRunReviewStatus.VALIDATED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, SeasonalCheckRunReviewStatus.VALIDATED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_seasonal_check_run_review("code-977", "label-777")
        item.status = SeasonalCheckRunReviewStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(SeasonalCheckRunReviewStatus.CREATED)


class MemorySeasonalCheckRunReviewStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_seasonal_check_run_review_store()
        item = new_seasonal_check_run_review("code-977", "label-777")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class SeasonalCheckRunReviewEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_seasonal_check_run_review_engine(new_registry())
        item = new_seasonal_check_run_review("code-977", "label-777")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class SeasonalCheckRunReviewViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_seasonal_check_run_review("code-977", "label-777")
        view = to_seasonal_check_run_review_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_seasonal_check_run_review_views([item, item])), 2, "views")
