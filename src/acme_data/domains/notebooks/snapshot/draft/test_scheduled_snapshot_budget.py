"""Tests of scheduled snapshot budget."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.snapshot.draft.scheduled_snapshot_budget import (
    ScheduledSnapshotBudgetStatus,
    new_memory_scheduled_snapshot_budget_store,
    new_scheduled_snapshot_budget,
)


class ScheduledSnapshotBudgetTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_scheduled_snapshot_budget("code-480", "title-158")
        self.assertEqual(item.status, ScheduledSnapshotBudgetStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_suspended(self) -> None:
        item = new_scheduled_snapshot_budget("code-480", "title-158")
        try:
            item.move_to(ScheduledSnapshotBudgetStatus.SUSPENDED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ScheduledSnapshotBudgetStatus.SUSPENDED, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_scheduled_snapshot_budget("code-480", "title-158")
        item.status = ScheduledSnapshotBudgetStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(ScheduledSnapshotBudgetStatus.DRAFT)


class MemoryScheduledSnapshotBudgetStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_scheduled_snapshot_budget_store()
        item = new_scheduled_snapshot_budget("code-480", "title-158")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")
