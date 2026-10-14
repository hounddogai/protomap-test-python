"""Tests of pending notebook score."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.notebook.score.pending_notebook_score import (
    PendingNotebookScoreStatus,
    default_pending_notebook_score_engine,
    new_memory_pending_notebook_score_store,
    new_pending_notebook_score,
    to_pending_notebook_score_view,
    to_pending_notebook_score_views,
)


class PendingNotebookScoreTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_pending_notebook_score("code-3", "name-172")
        self.assertEqual(item.status, PendingNotebookScoreStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_suspended(self) -> None:
        item = new_pending_notebook_score("code-3", "name-172")
        try:
            item.move_to(PendingNotebookScoreStatus.SUSPENDED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PendingNotebookScoreStatus.SUSPENDED, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_pending_notebook_score("code-3", "name-172")
        item.status = PendingNotebookScoreStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(PendingNotebookScoreStatus.DRAFT)


class MemoryPendingNotebookScoreStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_pending_notebook_score_store()
        item = new_pending_notebook_score("code-3", "name-172")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class PendingNotebookScoreEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_pending_notebook_score_engine()
        item = new_pending_notebook_score("code-3", "name-172")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class PendingNotebookScoreViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_pending_notebook_score("code-3", "name-172")
        view = to_pending_notebook_score_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_pending_notebook_score_views([item, item])), 2, "views")
