"""Tests of retention digest."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.retention.digest.retention_digest import (
    RetentionDigestStatus,
    new_memory_retention_digest_store,
    new_retention_digest,
    to_retention_digest_view,
    to_retention_digest_views,
)


class RetentionDigestTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_retention_digest("code-367", "label-399")
        self.assertEqual(item.status, RetentionDigestStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_approved(self) -> None:
        item = new_retention_digest("code-367", "label-399")
        try:
            item.move_to(RetentionDigestStatus.APPROVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RetentionDigestStatus.APPROVED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_retention_digest("code-367", "label-399")
        item.status = RetentionDigestStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(RetentionDigestStatus.PROPOSED)


class MemoryRetentionDigestStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_retention_digest_store()
        item = new_retention_digest("code-367", "label-399")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class RetentionDigestViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_retention_digest("code-367", "label-399")
        view = to_retention_digest_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_retention_digest_views([item, item])), 2, "views")
