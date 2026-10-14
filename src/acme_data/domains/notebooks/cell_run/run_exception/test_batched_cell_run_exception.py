"""Tests of batched cell run exception."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.cell_run.run_exception.batched_cell_run_exception import (
    BatchedCellRunExceptionStatus,
    default_batched_cell_run_exception_engine,
    new_batched_cell_run_exception,
)
from acme_data.kit.flags import new_registry


class BatchedCellRunExceptionTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_batched_cell_run_exception("code-132", "title-880")
        self.assertEqual(item.status, BatchedCellRunExceptionStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_running(self) -> None:
        item = new_batched_cell_run_exception("code-132", "title-880")
        try:
            item.move_to(BatchedCellRunExceptionStatus.RUNNING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, BatchedCellRunExceptionStatus.RUNNING, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_batched_cell_run_exception("code-132", "title-880")
        item.status = BatchedCellRunExceptionStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(BatchedCellRunExceptionStatus.NEW)


class BatchedCellRunExceptionEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_batched_cell_run_exception_engine(new_registry())
        item = new_batched_cell_run_exception("code-132", "title-880")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
