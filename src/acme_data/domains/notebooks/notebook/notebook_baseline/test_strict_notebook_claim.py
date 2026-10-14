"""Tests of strict notebook claim."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.notebook.notebook_baseline.strict_notebook_claim import (
    StrictNotebookClaimStatus,
    default_strict_notebook_claim_engine,
    new_memory_strict_notebook_claim_store,
    new_strict_notebook_claim,
    to_strict_notebook_claim_view,
    to_strict_notebook_claim_views,
)
from acme_data.kit.flags import new_registry


class StrictNotebookClaimTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_strict_notebook_claim("code-60", "name-652")
        self.assertEqual(item.status, StrictNotebookClaimStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_granted(self) -> None:
        item = new_strict_notebook_claim("code-60", "name-652")
        try:
            item.move_to(StrictNotebookClaimStatus.GRANTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, StrictNotebookClaimStatus.GRANTED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_strict_notebook_claim("code-60", "name-652")
        item.status = StrictNotebookClaimStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(StrictNotebookClaimStatus.REQUESTED)


class MemoryStrictNotebookClaimStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_strict_notebook_claim_store()
        item = new_strict_notebook_claim("code-60", "name-652")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class StrictNotebookClaimEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_strict_notebook_claim_engine(new_registry())
        item = new_strict_notebook_claim("code-60", "name-652")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class StrictNotebookClaimViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_strict_notebook_claim("code-60", "name-652")
        view = to_strict_notebook_claim_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_strict_notebook_claim_views([item, item])), 2, "views")
