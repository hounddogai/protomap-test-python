"""Tests of warehouse credit window."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.warehouse_credit.credit_baseline.warehouse_credit_window import (
    WarehouseCreditWindowStatus,
    new_memory_warehouse_credit_window_store,
    new_warehouse_credit_window,
)


class WarehouseCreditWindowTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_warehouse_credit_window("code-857", "label-391")
        self.assertEqual(item.status, WarehouseCreditWindowStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_rejected(self) -> None:
        item = new_warehouse_credit_window("code-857", "label-391")
        try:
            item.move_to(WarehouseCreditWindowStatus.REJECTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, WarehouseCreditWindowStatus.REJECTED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_warehouse_credit_window("code-857", "label-391")
        item.status = WarehouseCreditWindowStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(WarehouseCreditWindowStatus.PROPOSED)


class MemoryWarehouseCreditWindowStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_warehouse_credit_window_store()
        item = new_warehouse_credit_window("code-857", "label-391")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")
