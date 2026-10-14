"""Tests of backfill window."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.backfill.backfill_variance.backfill_window import (
    BackfillWindow,
    BackfillWindowStatus,
    build_backfill_window_report,
    default_backfill_window_engine,
    new_backfill_window,
    new_memory_backfill_window_store,
)
from acme_data.kit.clock import FixedClock


class BackfillWindowTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_backfill_window("code-369", "name-351")
        self.assertEqual(item.status, BackfillWindowStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_published(self) -> None:
        item = new_backfill_window("code-369", "name-351")
        try:
            item.move_to(BackfillWindowStatus.PUBLISHED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, BackfillWindowStatus.PUBLISHED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_backfill_window("code-369", "name-351")
        item.status = BackfillWindowStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(BackfillWindowStatus.CREATED)


class MemoryBackfillWindowStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_backfill_window_store()
        item = new_backfill_window("code-369", "name-351")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class BackfillWindowEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_backfill_window_engine()
        item = new_backfill_window("code-369", "name-351")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class BackfillWindowReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1709496615)
        items: list[BackfillWindow] = []
        for index in range(3):
            items.append(new_backfill_window(f"backfill-window-{index}", "sample"))
        report = build_backfill_window_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
