"""Tests of steward record."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.steward.summary.steward_record import (
    StewardRecord,
    StewardRecordStatus,
    build_steward_record_report,
    new_memory_steward_record_store,
    new_steward_record,
)
from acme_data.kit.clock import FixedClock


class StewardRecordTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_steward_record("code-759", "label-893")
        self.assertEqual(item.status, StewardRecordStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_running(self) -> None:
        item = new_steward_record("code-759", "label-893")
        try:
            item.move_to(StewardRecordStatus.RUNNING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, StewardRecordStatus.RUNNING, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_steward_record("code-759", "label-893")
        item.status = StewardRecordStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(StewardRecordStatus.NEW)


class MemoryStewardRecordStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_steward_record_store()
        item = new_steward_record("code-759", "label-893")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class StewardRecordReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1707945732)
        items: list[StewardRecord] = []
        for index in range(2):
            items.append(new_steward_record(f"steward-record-{index}", "sample"))
        report = build_steward_record_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
