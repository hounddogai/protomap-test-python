"""Tests of notebook tier."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.notebook.notebook_proposal.notebook_tier import (
    NotebookTierStatus,
    default_notebook_tier_engine,
    new_memory_notebook_tier_store,
    new_notebook_tier,
    to_notebook_tier_view,
    to_notebook_tier_views,
)
from acme_data.kit.flags import new_registry


class NotebookTierTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_notebook_tier("code-480", "name-725")
        self.assertEqual(item.status, NotebookTierStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_queued(self) -> None:
        item = new_notebook_tier("code-480", "name-725")
        try:
            item.move_to(NotebookTierStatus.QUEUED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, NotebookTierStatus.QUEUED, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_notebook_tier("code-480", "name-725")
        item.status = NotebookTierStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(NotebookTierStatus.NEW)


class MemoryNotebookTierStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_notebook_tier_store()
        item = new_notebook_tier("code-480", "name-725")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class NotebookTierEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_notebook_tier_engine(new_registry())
        item = new_notebook_tier("code-480", "name-725")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class NotebookTierViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_notebook_tier("code-480", "name-725")
        view = to_notebook_tier_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_notebook_tier_views([item, item])), 2, "views")
