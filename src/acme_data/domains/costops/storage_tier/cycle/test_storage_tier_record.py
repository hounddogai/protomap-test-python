"""Tests of storage tier record."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.storage_tier.cycle.storage_tier_record import (
    StorageTierRecordStatus,
    default_storage_tier_record_engine,
    new_memory_storage_tier_record_store,
    new_storage_tier_record,
    to_storage_tier_record_view,
    to_storage_tier_record_views,
)
from acme_data.kit.flags import new_registry


class StorageTierRecordTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_storage_tier_record("code-721", "name-709")
        self.assertEqual(item.status, StorageTierRecordStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_revoked(self) -> None:
        item = new_storage_tier_record("code-721", "name-709")
        try:
            item.move_to(StorageTierRecordStatus.REVOKED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, StorageTierRecordStatus.REVOKED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_storage_tier_record("code-721", "name-709")
        item.status = StorageTierRecordStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(StorageTierRecordStatus.REQUESTED)


class MemoryStorageTierRecordStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_storage_tier_record_store()
        item = new_storage_tier_record("code-721", "name-709")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class StorageTierRecordEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_storage_tier_record_engine(new_registry())
        item = new_storage_tier_record("code-721", "name-709")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class StorageTierRecordViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_storage_tier_record("code-721", "name-709")
        view = to_storage_tier_record_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_storage_tier_record_views([item, item])), 2, "views")
