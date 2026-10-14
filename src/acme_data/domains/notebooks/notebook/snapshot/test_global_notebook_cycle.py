"""Tests of global notebook cycle."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.notebook.snapshot.global_notebook_cycle import (
    GlobalNotebookCycleStatus,
    new_global_notebook_cycle,
    new_memory_global_notebook_cycle_store,
)


class GlobalNotebookCycleTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_global_notebook_cycle("code-484", "title-154")
        self.assertEqual(item.status, GlobalNotebookCycleStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_published(self) -> None:
        item = new_global_notebook_cycle("code-484", "title-154")
        try:
            item.move_to(GlobalNotebookCycleStatus.PUBLISHED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, GlobalNotebookCycleStatus.PUBLISHED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_global_notebook_cycle("code-484", "title-154")
        item.status = GlobalNotebookCycleStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(GlobalNotebookCycleStatus.CREATED)


class MemoryGlobalNotebookCycleStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_global_notebook_cycle_store()
        item = new_global_notebook_cycle("code-484", "title-154")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")
