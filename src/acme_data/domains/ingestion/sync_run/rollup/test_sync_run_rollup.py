"""Tests of sync run rollup."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.sync_run.rollup.sync_run_rollup import (
    SyncRunRollupStatus,
    new_memory_sync_run_rollup_store,
    new_sync_run_rollup,
    to_sync_run_rollup_view,
    to_sync_run_rollup_views,
)


class SyncRunRollupTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_sync_run_rollup("code-783", "label-970")
        self.assertEqual(item.status, SyncRunRollupStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_queued(self) -> None:
        item = new_sync_run_rollup("code-783", "label-970")
        try:
            item.move_to(SyncRunRollupStatus.QUEUED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, SyncRunRollupStatus.QUEUED, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_sync_run_rollup("code-783", "label-970")
        item.status = SyncRunRollupStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(SyncRunRollupStatus.NEW)


class MemorySyncRunRollupStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_sync_run_rollup_store()
        item = new_sync_run_rollup("code-783", "label-970")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class SyncRunRollupViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_sync_run_rollup("code-783", "label-970")
        view = to_sync_run_rollup_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_sync_run_rollup_views([item, item])), 2, "views")
