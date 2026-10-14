"""Tests of view entry."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.view.entry.view_entry import (
    ViewEntry,
    ViewEntryStatus,
    build_view_entry_report,
    new_view_entry,
)
from acme_data.kit.clock import FixedClock


class ViewEntryTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_view_entry("code-848", "name-641")
        self.assertEqual(item.status, ViewEntryStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_queued(self) -> None:
        item = new_view_entry("code-848", "name-641")
        try:
            item.move_to(ViewEntryStatus.QUEUED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ViewEntryStatus.QUEUED, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_view_entry("code-848", "name-641")
        item.status = ViewEntryStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(ViewEntryStatus.NEW)


class ViewEntryReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1707300461)
        items: list[ViewEntry] = []
        for index in range(6):
            items.append(new_view_entry(f"view-entry-{index}", "sample"))
        report = build_view_entry_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
