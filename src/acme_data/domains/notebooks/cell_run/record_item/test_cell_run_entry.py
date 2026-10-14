"""Tests of cell run entry."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.cell_run.record_item.cell_run_entry import (
    CellRunEntryStatus,
    default_cell_run_entry_engine,
    new_cell_run_entry,
)
from acme_data.kit.flags import new_registry


class CellRunEntryTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_cell_run_entry("code-909", "title-396")
        self.assertEqual(item.status, CellRunEntryStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_queued(self) -> None:
        item = new_cell_run_entry("code-909", "title-396")
        try:
            item.move_to(CellRunEntryStatus.QUEUED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, CellRunEntryStatus.QUEUED, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_cell_run_entry("code-909", "title-396")
        item.status = CellRunEntryStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(CellRunEntryStatus.NEW)


class CellRunEntryEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_cell_run_entry_engine(new_registry())
        item = new_cell_run_entry("code-909", "title-396")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
