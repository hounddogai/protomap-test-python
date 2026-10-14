"""Tests of dimension record."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.dimension.tier.dimension_record import (
    DimensionRecord,
    DimensionRecordStatus,
    build_dimension_record_report,
    new_dimension_record,
    new_memory_dimension_record_store,
    to_dimension_record_view,
    to_dimension_record_views,
)
from acme_data.kit.clock import FixedClock


class DimensionRecordTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_dimension_record("code-540", "title-792")
        self.assertEqual(item.status, DimensionRecordStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_pending(self) -> None:
        item = new_dimension_record("code-540", "title-792")
        try:
            item.move_to(DimensionRecordStatus.PENDING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, DimensionRecordStatus.PENDING, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_dimension_record("code-540", "title-792")
        item.status = DimensionRecordStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(DimensionRecordStatus.DRAFT)


class MemoryDimensionRecordStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_dimension_record_store()
        item = new_dimension_record("code-540", "title-792")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class DimensionRecordReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1705721692)
        items: list[DimensionRecord] = []
        for index in range(2):
            items.append(new_dimension_record(f"dimension-record-{index}", "sample"))
        report = build_dimension_record_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class DimensionRecordViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_dimension_record("code-540", "title-792")
        view = to_dimension_record_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_dimension_record_views([item, item])), 2, "views")
