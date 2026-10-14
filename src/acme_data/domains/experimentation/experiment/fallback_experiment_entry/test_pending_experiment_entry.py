"""Tests of pending experiment entry."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.experiment.fallback_experiment_entry.pending_experiment_entry import (
    PendingExperimentEntryStatus,
    new_memory_pending_experiment_entry_store,
    new_pending_experiment_entry,
    to_pending_experiment_entry_view,
    to_pending_experiment_entry_views,
)


class PendingExperimentEntryTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_pending_experiment_entry("code-622", "name-265")
        self.assertEqual(item.status, PendingExperimentEntryStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_reopened(self) -> None:
        item = new_pending_experiment_entry("code-622", "name-265")
        try:
            item.move_to(PendingExperimentEntryStatus.REOPENED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PendingExperimentEntryStatus.REOPENED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_pending_experiment_entry("code-622", "name-265")
        item.status = PendingExperimentEntryStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(PendingExperimentEntryStatus.OPEN)


class MemoryPendingExperimentEntryStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_pending_experiment_entry_store()
        item = new_pending_experiment_entry("code-622", "name-265")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class PendingExperimentEntryViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_pending_experiment_entry("code-622", "name-265")
        view = to_pending_experiment_entry_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_pending_experiment_entry_views([item, item])), 2, "views")
