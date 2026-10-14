"""Tests of lenient snapshot notice."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.snapshot.claim.lenient_snapshot_notice import (
    LenientSnapshotNoticeStatus,
    new_lenient_snapshot_notice,
    new_memory_lenient_snapshot_notice_store,
    to_lenient_snapshot_notice_view,
    to_lenient_snapshot_notice_views,
)


class LenientSnapshotNoticeTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_lenient_snapshot_notice("code-439", "title-218")
        self.assertEqual(item.status, LenientSnapshotNoticeStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_cancelled(self) -> None:
        item = new_lenient_snapshot_notice("code-439", "title-218")
        try:
            item.move_to(LenientSnapshotNoticeStatus.CANCELLED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, LenientSnapshotNoticeStatus.CANCELLED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_lenient_snapshot_notice("code-439", "title-218")
        item.status = LenientSnapshotNoticeStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(LenientSnapshotNoticeStatus.PLANNED)


class MemoryLenientSnapshotNoticeStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_lenient_snapshot_notice_store()
        item = new_lenient_snapshot_notice("code-439", "title-218")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class LenientSnapshotNoticeViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_lenient_snapshot_notice("code-439", "title-218")
        view = to_lenient_snapshot_notice_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_lenient_snapshot_notice_views([item, item])), 2, "views")
