"""Tests of manual purpose cycle."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.purpose.purpose_notice.manual_purpose_cycle import (
    ManualPurposeCycleStatus,
    new_manual_purpose_cycle,
    new_memory_manual_purpose_cycle_store,
    to_manual_purpose_cycle_view,
    to_manual_purpose_cycle_views,
)


class ManualPurposeCycleTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_manual_purpose_cycle("code-300", "title-464")
        self.assertEqual(item.status, ManualPurposeCycleStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_scheduled(self) -> None:
        item = new_manual_purpose_cycle("code-300", "title-464")
        try:
            item.move_to(ManualPurposeCycleStatus.SCHEDULED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ManualPurposeCycleStatus.SCHEDULED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_manual_purpose_cycle("code-300", "title-464")
        item.status = ManualPurposeCycleStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(ManualPurposeCycleStatus.PLANNED)


class MemoryManualPurposeCycleStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_manual_purpose_cycle_store()
        item = new_manual_purpose_cycle("code-300", "title-464")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ManualPurposeCycleViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_manual_purpose_cycle("code-300", "title-464")
        view = to_manual_purpose_cycle_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_manual_purpose_cycle_views([item, item])), 2, "views")
