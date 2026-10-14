"""Tests of scheduled cell run quota."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.cell_run.quota.scheduled_cell_run_quota import (
    ScheduledCellRunQuotaStatus,
    new_memory_scheduled_cell_run_quota_store,
    new_scheduled_cell_run_quota,
)


class ScheduledCellRunQuotaTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_scheduled_cell_run_quota("code-577", "label-871")
        self.assertEqual(item.status, ScheduledCellRunQuotaStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_running(self) -> None:
        item = new_scheduled_cell_run_quota("code-577", "label-871")
        try:
            item.move_to(ScheduledCellRunQuotaStatus.RUNNING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ScheduledCellRunQuotaStatus.RUNNING, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_scheduled_cell_run_quota("code-577", "label-871")
        item.status = ScheduledCellRunQuotaStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(ScheduledCellRunQuotaStatus.NEW)


class MemoryScheduledCellRunQuotaStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_scheduled_cell_run_quota_store()
        item = new_scheduled_cell_run_quota("code-577", "label-871")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")
