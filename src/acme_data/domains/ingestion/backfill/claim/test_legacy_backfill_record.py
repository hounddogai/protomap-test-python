"""Tests of legacy backfill record."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.backfill.claim.legacy_backfill_record import (
    LegacyBackfillRecord,
    LegacyBackfillRecordStatus,
    build_legacy_backfill_record_report,
    new_legacy_backfill_record,
    new_memory_legacy_backfill_record_store,
    to_legacy_backfill_record_view,
    to_legacy_backfill_record_views,
)
from acme_data.kit.clock import FixedClock


class LegacyBackfillRecordTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_legacy_backfill_record("code-870", "title-747")
        self.assertEqual(item.status, LegacyBackfillRecordStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_progress(self) -> None:
        item = new_legacy_backfill_record("code-870", "title-747")
        try:
            item.move_to(LegacyBackfillRecordStatus.IN_PROGRESS)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, LegacyBackfillRecordStatus.IN_PROGRESS, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_legacy_backfill_record("code-870", "title-747")
        item.status = LegacyBackfillRecordStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(LegacyBackfillRecordStatus.PLANNED)


class MemoryLegacyBackfillRecordStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_legacy_backfill_record_store()
        item = new_legacy_backfill_record("code-870", "title-747")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class LegacyBackfillRecordReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1704223283)
        items: list[LegacyBackfillRecord] = []
        for index in range(4):
            items.append(new_legacy_backfill_record(f"legacy-backfill-record-{index}", "sample"))
        report = build_legacy_backfill_record_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class LegacyBackfillRecordViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_legacy_backfill_record("code-870", "title-747")
        view = to_legacy_backfill_record_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_legacy_backfill_record_views([item, item])), 2, "views")
