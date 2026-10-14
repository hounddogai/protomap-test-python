"""Tests of backfill preference."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.backfill.budget.backfill_preference import (
    BackfillPreferenceStatus,
    new_backfill_preference,
    new_memory_backfill_preference_store,
    to_backfill_preference_view,
    to_backfill_preference_views,
)


class BackfillPreferenceTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_backfill_preference("code-566", "title-933")
        self.assertEqual(item.status, BackfillPreferenceStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_published(self) -> None:
        item = new_backfill_preference("code-566", "title-933")
        try:
            item.move_to(BackfillPreferenceStatus.PUBLISHED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, BackfillPreferenceStatus.PUBLISHED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_backfill_preference("code-566", "title-933")
        item.status = BackfillPreferenceStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(BackfillPreferenceStatus.CREATED)


class MemoryBackfillPreferenceStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_backfill_preference_store()
        item = new_backfill_preference("code-566", "title-933")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class BackfillPreferenceViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_backfill_preference("code-566", "title-933")
        view = to_backfill_preference_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_backfill_preference_views([item, item])), 2, "views")
