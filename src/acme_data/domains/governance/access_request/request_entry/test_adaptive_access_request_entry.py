"""Tests of adaptive access request entry."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.access_request.request_entry.adaptive_access_request_entry import (
    AdaptiveAccessRequestEntryStatus,
    new_adaptive_access_request_entry,
    new_memory_adaptive_access_request_entry_store,
)


class AdaptiveAccessRequestEntryTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_adaptive_access_request_entry("code-67", "label-656")
        self.assertEqual(item.status, AdaptiveAccessRequestEntryStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_pending(self) -> None:
        item = new_adaptive_access_request_entry("code-67", "label-656")
        try:
            item.move_to(AdaptiveAccessRequestEntryStatus.PENDING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, AdaptiveAccessRequestEntryStatus.PENDING, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_adaptive_access_request_entry("code-67", "label-656")
        item.status = AdaptiveAccessRequestEntryStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(AdaptiveAccessRequestEntryStatus.DRAFT)


class MemoryAdaptiveAccessRequestEntryStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_adaptive_access_request_entry_store()
        item = new_adaptive_access_request_entry("code-67", "label-656")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")
