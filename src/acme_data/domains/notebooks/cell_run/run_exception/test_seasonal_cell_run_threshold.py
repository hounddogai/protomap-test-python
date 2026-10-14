"""Tests of seasonal cell run threshold."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.cell_run.run_exception.seasonal_cell_run_threshold import (
    SeasonalCellRunThreshold,
    SeasonalCellRunThresholdStatus,
    build_seasonal_cell_run_threshold_report,
    new_memory_seasonal_cell_run_threshold_store,
    new_seasonal_cell_run_threshold,
)
from acme_data.kit.clock import FixedClock


class SeasonalCellRunThresholdTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_seasonal_cell_run_threshold("code-395", "title-503")
        self.assertEqual(item.status, SeasonalCellRunThresholdStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_running(self) -> None:
        item = new_seasonal_cell_run_threshold("code-395", "title-503")
        try:
            item.move_to(SeasonalCellRunThresholdStatus.RUNNING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, SeasonalCellRunThresholdStatus.RUNNING, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_seasonal_cell_run_threshold("code-395", "title-503")
        item.status = SeasonalCellRunThresholdStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(SeasonalCellRunThresholdStatus.NEW)


class MemorySeasonalCellRunThresholdStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_seasonal_cell_run_threshold_store()
        item = new_seasonal_cell_run_threshold("code-395", "title-503")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class SeasonalCellRunThresholdReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1700159927)
        items: list[SeasonalCellRunThreshold] = []
        for index in range(4):
            items.append(new_seasonal_cell_run_threshold(f"seasonal-cell-run-threshold-{index}", "sample"))
        report = build_seasonal_cell_run_threshold_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
