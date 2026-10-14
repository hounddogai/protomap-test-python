"""Tests of seasonal sync run budget."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.sync_run.agreement.seasonal_sync_run_budget import (
    SeasonalSyncRunBudgetStatus,
    new_memory_seasonal_sync_run_budget_store,
    new_seasonal_sync_run_budget,
)


class SeasonalSyncRunBudgetTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_seasonal_sync_run_budget("code-27", "title-668")
        self.assertEqual(item.status, SeasonalSyncRunBudgetStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_ready(self) -> None:
        item = new_seasonal_sync_run_budget("code-27", "title-668")
        try:
            item.move_to(SeasonalSyncRunBudgetStatus.READY)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, SeasonalSyncRunBudgetStatus.READY, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_seasonal_sync_run_budget("code-27", "title-668")
        item.status = SeasonalSyncRunBudgetStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(SeasonalSyncRunBudgetStatus.IDLE)


class MemorySeasonalSyncRunBudgetStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_seasonal_sync_run_budget_store()
        item = new_seasonal_sync_run_budget("code-27", "title-668")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")
