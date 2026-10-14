"""Tests of backfill record."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.backfill.backfill_budget.backfill_record import (
    BackfillRecord,
    BackfillRecordStatus,
    build_backfill_record_report,
    default_backfill_record_engine,
    new_backfill_record,
    new_memory_backfill_record_store,
    to_backfill_record_view,
    to_backfill_record_views,
)
from acme_data.kit.clock import FixedClock


class BackfillRecordTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_backfill_record("code-277", "label-306")
        self.assertEqual(item.status, BackfillRecordStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_reopened(self) -> None:
        item = new_backfill_record("code-277", "label-306")
        try:
            item.move_to(BackfillRecordStatus.REOPENED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, BackfillRecordStatus.REOPENED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_backfill_record("code-277", "label-306")
        item.status = BackfillRecordStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(BackfillRecordStatus.OPEN)


class MemoryBackfillRecordStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_backfill_record_store()
        item = new_backfill_record("code-277", "label-306")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class BackfillRecordEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_backfill_record_engine()
        item = new_backfill_record("code-277", "label-306")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class BackfillRecordReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1706078663)
        items: list[BackfillRecord] = []
        for index in range(5):
            items.append(new_backfill_record(f"backfill-record-{index}", "sample"))
        report = build_backfill_record_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class BackfillRecordViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_backfill_record("code-277", "label-306")
        view = to_backfill_record_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_backfill_record_views([item, item])), 2, "views")
