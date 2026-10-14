"""Tests of sync run summary."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.sync_run.forecast.sync_run_summary import (
    SyncRunSummaryStatus,
    new_memory_sync_run_summary_store,
    new_sync_run_summary,
    to_sync_run_summary_view,
    to_sync_run_summary_views,
)


class SyncRunSummaryTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_sync_run_summary("code-763", "name-492")
        self.assertEqual(item.status, SyncRunSummaryStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_progress(self) -> None:
        item = new_sync_run_summary("code-763", "name-492")
        try:
            item.move_to(SyncRunSummaryStatus.IN_PROGRESS)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, SyncRunSummaryStatus.IN_PROGRESS, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_sync_run_summary("code-763", "name-492")
        item.status = SyncRunSummaryStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(SyncRunSummaryStatus.PLANNED)


class MemorySyncRunSummaryStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_sync_run_summary_store()
        item = new_sync_run_summary("code-763", "name-492")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class SyncRunSummaryViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_sync_run_summary("code-763", "name-492")
        view = to_sync_run_summary_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_sync_run_summary_views([item, item])), 2, "views")
