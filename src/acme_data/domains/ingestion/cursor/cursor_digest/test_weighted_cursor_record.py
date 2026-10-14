"""Tests of weighted cursor record."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.cursor.cursor_digest.weighted_cursor_record import (
    WeightedCursorRecordStatus,
    new_memory_weighted_cursor_record_store,
    new_weighted_cursor_record,
    to_weighted_cursor_record_view,
    to_weighted_cursor_record_views,
)


class WeightedCursorRecordTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_weighted_cursor_record("code-861", "label-612")
        self.assertEqual(item.status, WeightedCursorRecordStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_reopened(self) -> None:
        item = new_weighted_cursor_record("code-861", "label-612")
        try:
            item.move_to(WeightedCursorRecordStatus.REOPENED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, WeightedCursorRecordStatus.REOPENED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_weighted_cursor_record("code-861", "label-612")
        item.status = WeightedCursorRecordStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(WeightedCursorRecordStatus.OPEN)


class MemoryWeightedCursorRecordStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_weighted_cursor_record_store()
        item = new_weighted_cursor_record("code-861", "label-612")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class WeightedCursorRecordViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_weighted_cursor_record("code-861", "label-612")
        view = to_weighted_cursor_record_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_weighted_cursor_record_views([item, item])), 2, "views")
