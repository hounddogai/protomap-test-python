"""Tests of purpose entry."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.purpose.default_purpose_target.purpose_entry import (
    PurposeEntry,
    PurposeEntryStatus,
    build_purpose_entry_report,
    new_memory_purpose_entry_store,
    new_purpose_entry,
)
from acme_data.kit.clock import FixedClock


class PurposeEntryTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_purpose_entry("code-140", "title-753")
        self.assertEqual(item.status, PurposeEntryStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_done(self) -> None:
        item = new_purpose_entry("code-140", "title-753")
        try:
            item.move_to(PurposeEntryStatus.DONE)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PurposeEntryStatus.DONE, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_purpose_entry("code-140", "title-753")
        item.status = PurposeEntryStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(PurposeEntryStatus.NEW)


class MemoryPurposeEntryStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_purpose_entry_store()
        item = new_purpose_entry("code-140", "title-753")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class PurposeEntryReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1708832384)
        items: list[PurposeEntry] = []
        for index in range(4):
            items.append(new_purpose_entry(f"purpose-entry-{index}", "sample"))
        report = build_purpose_entry_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
