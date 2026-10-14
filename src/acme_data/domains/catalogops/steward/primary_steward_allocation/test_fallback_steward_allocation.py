"""Tests of fallback steward allocation."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.steward.primary_steward_allocation.fallback_steward_allocation import (
    FallbackStewardAllocationStatus,
    new_fallback_steward_allocation,
    new_memory_fallback_steward_allocation_store,
)


class FallbackStewardAllocationTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_fallback_steward_allocation("code-693", "label-374")
        self.assertEqual(item.status, FallbackStewardAllocationStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_running(self) -> None:
        item = new_fallback_steward_allocation("code-693", "label-374")
        try:
            item.move_to(FallbackStewardAllocationStatus.RUNNING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, FallbackStewardAllocationStatus.RUNNING, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_fallback_steward_allocation("code-693", "label-374")
        item.status = FallbackStewardAllocationStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(FallbackStewardAllocationStatus.NEW)


class MemoryFallbackStewardAllocationStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_fallback_steward_allocation_store()
        item = new_fallback_steward_allocation("code-693", "label-374")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")
