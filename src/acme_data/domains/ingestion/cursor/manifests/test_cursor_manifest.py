"""Tests of cursor manifest."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.cursor.manifests.cursor_manifest import (
    CursorManifestStatus,
    new_cursor_manifest,
    new_memory_cursor_manifest_store,
    to_cursor_manifest_view,
    to_cursor_manifest_views,
)


class CursorManifestTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_cursor_manifest("code-847", "label-848")
        self.assertEqual(item.status, CursorManifestStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_pending(self) -> None:
        item = new_cursor_manifest("code-847", "label-848")
        try:
            item.move_to(CursorManifestStatus.PENDING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, CursorManifestStatus.PENDING, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_cursor_manifest("code-847", "label-848")
        item.status = CursorManifestStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(CursorManifestStatus.DRAFT)


class MemoryCursorManifestStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_cursor_manifest_store()
        item = new_cursor_manifest("code-847", "label-848")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class CursorManifestViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_cursor_manifest("code-847", "label-848")
        view = to_cursor_manifest_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_cursor_manifest_views([item, item])), 2, "views")
