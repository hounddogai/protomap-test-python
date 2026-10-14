"""Tests of backfill forecast."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.backfill.variance.backfill_forecast import (
    BackfillForecastStatus,
    default_backfill_forecast_engine,
    new_backfill_forecast,
    new_memory_backfill_forecast_store,
    to_backfill_forecast_view,
    to_backfill_forecast_views,
)


class BackfillForecastTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_backfill_forecast("code-339", "label-872")
        self.assertEqual(item.status, BackfillForecastStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_review(self) -> None:
        item = new_backfill_forecast("code-339", "label-872")
        try:
            item.move_to(BackfillForecastStatus.IN_REVIEW)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, BackfillForecastStatus.IN_REVIEW, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_backfill_forecast("code-339", "label-872")
        item.status = BackfillForecastStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(BackfillForecastStatus.OPEN)


class MemoryBackfillForecastStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_backfill_forecast_store()
        item = new_backfill_forecast("code-339", "label-872")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class BackfillForecastEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_backfill_forecast_engine()
        item = new_backfill_forecast("code-339", "label-872")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class BackfillForecastViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_backfill_forecast("code-339", "label-872")
        view = to_backfill_forecast_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_backfill_forecast_views([item, item])), 2, "views")
