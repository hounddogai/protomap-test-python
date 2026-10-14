"""Tests of scheduled warehouse credit override."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.warehouse_credit.default_credit_budget.scheduled_warehouse_credit_override import (
    ScheduledWarehouseCreditOverrideStatus,
    new_memory_scheduled_warehouse_credit_override_store,
    new_scheduled_warehouse_credit_override,
    to_scheduled_warehouse_credit_override_view,
    to_scheduled_warehouse_credit_override_views,
)


class ScheduledWarehouseCreditOverrideTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_scheduled_warehouse_credit_override("code-843", "title-688")
        self.assertEqual(item.status, ScheduledWarehouseCreditOverrideStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_completed(self) -> None:
        item = new_scheduled_warehouse_credit_override("code-843", "title-688")
        try:
            item.move_to(ScheduledWarehouseCreditOverrideStatus.COMPLETED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ScheduledWarehouseCreditOverrideStatus.COMPLETED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_scheduled_warehouse_credit_override("code-843", "title-688")
        item.status = ScheduledWarehouseCreditOverrideStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(ScheduledWarehouseCreditOverrideStatus.PLANNED)


class MemoryScheduledWarehouseCreditOverrideStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_scheduled_warehouse_credit_override_store()
        item = new_scheduled_warehouse_credit_override("code-843", "title-688")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ScheduledWarehouseCreditOverrideViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_scheduled_warehouse_credit_override("code-843", "title-688")
        view = to_scheduled_warehouse_credit_override_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_scheduled_warehouse_credit_override_views([item, item])), 2, "views")
