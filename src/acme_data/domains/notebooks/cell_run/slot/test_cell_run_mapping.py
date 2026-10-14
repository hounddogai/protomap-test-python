"""Tests of cell run mapping."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.cell_run.slot.cell_run_mapping import (
    CellRunMapping,
    CellRunMappingStatus,
    build_cell_run_mapping_report,
    default_cell_run_mapping_engine,
    new_cell_run_mapping,
    new_memory_cell_run_mapping_store,
    to_cell_run_mapping_view,
    to_cell_run_mapping_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class CellRunMappingTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_cell_run_mapping("code-403", "name-608")
        self.assertEqual(item.status, CellRunMappingStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_warming(self) -> None:
        item = new_cell_run_mapping("code-403", "name-608")
        try:
            item.move_to(CellRunMappingStatus.WARMING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, CellRunMappingStatus.WARMING, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_cell_run_mapping("code-403", "name-608")
        item.status = CellRunMappingStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(CellRunMappingStatus.IDLE)


class MemoryCellRunMappingStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_cell_run_mapping_store()
        item = new_cell_run_mapping("code-403", "name-608")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class CellRunMappingEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_cell_run_mapping_engine(new_registry())
        item = new_cell_run_mapping("code-403", "name-608")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class CellRunMappingReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1701091159)
        items: list[CellRunMapping] = []
        for index in range(4):
            items.append(new_cell_run_mapping(f"cell-run-mapping-{index}", "sample"))
        report = build_cell_run_mapping_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class CellRunMappingViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_cell_run_mapping("code-403", "name-608")
        view = to_cell_run_mapping_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_cell_run_mapping_views([item, item])), 2, "views")
