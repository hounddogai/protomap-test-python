"""Tests of pending sync run forecast."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.sync_run.forecast.pending_sync_run_forecast import (
    PendingSyncRunForecastStatus,
    new_memory_pending_sync_run_forecast_store,
    new_pending_sync_run_forecast,
    to_pending_sync_run_forecast_view,
    to_pending_sync_run_forecast_views,
)


class PendingSyncRunForecastTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_pending_sync_run_forecast("code-185", "name-143")
        self.assertEqual(item.status, PendingSyncRunForecastStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_approved(self) -> None:
        item = new_pending_sync_run_forecast("code-185", "name-143")
        try:
            item.move_to(PendingSyncRunForecastStatus.APPROVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PendingSyncRunForecastStatus.APPROVED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_pending_sync_run_forecast("code-185", "name-143")
        item.status = PendingSyncRunForecastStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(PendingSyncRunForecastStatus.PROPOSED)


class MemoryPendingSyncRunForecastStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_pending_sync_run_forecast_store()
        item = new_pending_sync_run_forecast("code-185", "name-143")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class PendingSyncRunForecastViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_pending_sync_run_forecast("code-185", "name-143")
        view = to_pending_sync_run_forecast_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_pending_sync_run_forecast_views([item, item])), 2, "views")
