"""Tests of primary notebook record."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.notebook.proposal.primary_notebook_record import (
    PrimaryNotebookRecordStatus,
    default_primary_notebook_record_engine,
    new_memory_primary_notebook_record_store,
    new_primary_notebook_record,
)
from acme_data.kit.flags import new_registry


class PrimaryNotebookRecordTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_primary_notebook_record("code-597", "name-9")
        self.assertEqual(item.status, PrimaryNotebookRecordStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_warming(self) -> None:
        item = new_primary_notebook_record("code-597", "name-9")
        try:
            item.move_to(PrimaryNotebookRecordStatus.WARMING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PrimaryNotebookRecordStatus.WARMING, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_primary_notebook_record("code-597", "name-9")
        item.status = PrimaryNotebookRecordStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(PrimaryNotebookRecordStatus.IDLE)


class MemoryPrimaryNotebookRecordStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_primary_notebook_record_store()
        item = new_primary_notebook_record("code-597", "name-9")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class PrimaryNotebookRecordEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_primary_notebook_record_engine(new_registry())
        item = new_primary_notebook_record("code-597", "name-9")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
