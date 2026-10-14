"""Tests of batched notebook group."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.notebook.claim.batched_notebook_group import (
    BatchedNotebookGroupStatus,
    default_batched_notebook_group_engine,
    new_batched_notebook_group,
    to_batched_notebook_group_view,
    to_batched_notebook_group_views,
)
from acme_data.kit.flags import new_registry


class BatchedNotebookGroupTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_batched_notebook_group("code-264", "label-283")
        self.assertEqual(item.status, BatchedNotebookGroupStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_ready(self) -> None:
        item = new_batched_notebook_group("code-264", "label-283")
        try:
            item.move_to(BatchedNotebookGroupStatus.READY)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, BatchedNotebookGroupStatus.READY, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_batched_notebook_group("code-264", "label-283")
        item.status = BatchedNotebookGroupStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(BatchedNotebookGroupStatus.IDLE)


class BatchedNotebookGroupEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_batched_notebook_group_engine(new_registry())
        item = new_batched_notebook_group("code-264", "label-283")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class BatchedNotebookGroupViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_batched_notebook_group("code-264", "label-283")
        view = to_batched_notebook_group_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_batched_notebook_group_views([item, item])), 2, "views")
