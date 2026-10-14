"""Tests of manual storage tier notice."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.storage_tier.variance.manual_storage_tier_notice import (
    ManualStorageTierNoticeStatus,
    new_manual_storage_tier_notice,
    new_memory_manual_storage_tier_notice_store,
)


class ManualStorageTierNoticeTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_manual_storage_tier_notice("code-446", "title-137")
        self.assertEqual(item.status, ManualStorageTierNoticeStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_done(self) -> None:
        item = new_manual_storage_tier_notice("code-446", "title-137")
        try:
            item.move_to(ManualStorageTierNoticeStatus.DONE)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ManualStorageTierNoticeStatus.DONE, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_manual_storage_tier_notice("code-446", "title-137")
        item.status = ManualStorageTierNoticeStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(ManualStorageTierNoticeStatus.NEW)


class MemoryManualStorageTierNoticeStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_manual_storage_tier_notice_store()
        item = new_manual_storage_tier_notice("code-446", "title-137")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")
