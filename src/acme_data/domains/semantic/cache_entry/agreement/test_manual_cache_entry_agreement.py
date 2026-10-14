"""Tests of manual cache entry agreement."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.cache_entry.agreement.manual_cache_entry_agreement import (
    ManualCacheEntryAgreementStatus,
    new_manual_cache_entry_agreement,
    new_memory_manual_cache_entry_agreement_store,
)


class ManualCacheEntryAgreementTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_manual_cache_entry_agreement("code-917", "label-201")
        self.assertEqual(item.status, ManualCacheEntryAgreementStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_resolved(self) -> None:
        item = new_manual_cache_entry_agreement("code-917", "label-201")
        try:
            item.move_to(ManualCacheEntryAgreementStatus.RESOLVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ManualCacheEntryAgreementStatus.RESOLVED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_manual_cache_entry_agreement("code-917", "label-201")
        item.status = ManualCacheEntryAgreementStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(ManualCacheEntryAgreementStatus.OPEN)


class MemoryManualCacheEntryAgreementStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_manual_cache_entry_agreement_store()
        item = new_manual_cache_entry_agreement("code-917", "label-201")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")
