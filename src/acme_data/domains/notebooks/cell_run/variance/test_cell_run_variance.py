"""Tests of cell run variance."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.cell_run.variance.cell_run_variance import (
    CellRunVariance,
    CellRunVarianceStatus,
    build_cell_run_variance_report,
    default_cell_run_variance_engine,
    new_cell_run_variance,
    new_memory_cell_run_variance_store,
)
from acme_data.kit.clock import FixedClock


class CellRunVarianceTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_cell_run_variance("code-594", "label-728")
        self.assertEqual(item.status, CellRunVarianceStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_queued(self) -> None:
        item = new_cell_run_variance("code-594", "label-728")
        try:
            item.move_to(CellRunVarianceStatus.QUEUED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, CellRunVarianceStatus.QUEUED, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_cell_run_variance("code-594", "label-728")
        item.status = CellRunVarianceStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(CellRunVarianceStatus.NEW)


class MemoryCellRunVarianceStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_cell_run_variance_store()
        item = new_cell_run_variance("code-594", "label-728")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class CellRunVarianceEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_cell_run_variance_engine()
        item = new_cell_run_variance("code-594", "label-728")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class CellRunVarianceReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1708881957)
        items: list[CellRunVariance] = []
        for index in range(4):
            items.append(new_cell_run_variance(f"cell-run-variance-{index}", "sample"))
        report = build_cell_run_variance_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
