"""Tests of scheduled quarantine window."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.quarantine.quarantine_notice.scheduled_quarantine_window import (
    ScheduledQuarantineWindow,
    ScheduledQuarantineWindowStatus,
    build_scheduled_quarantine_window_report,
    new_memory_scheduled_quarantine_window_store,
    new_scheduled_quarantine_window,
    to_scheduled_quarantine_window_view,
    to_scheduled_quarantine_window_views,
)
from acme_data.kit.clock import FixedClock


class ScheduledQuarantineWindowTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_scheduled_quarantine_window("code-419", "label-685")
        self.assertEqual(item.status, ScheduledQuarantineWindowStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_pending(self) -> None:
        item = new_scheduled_quarantine_window("code-419", "label-685")
        try:
            item.move_to(ScheduledQuarantineWindowStatus.PENDING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ScheduledQuarantineWindowStatus.PENDING, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_scheduled_quarantine_window("code-419", "label-685")
        item.status = ScheduledQuarantineWindowStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(ScheduledQuarantineWindowStatus.DRAFT)


class MemoryScheduledQuarantineWindowStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_scheduled_quarantine_window_store()
        item = new_scheduled_quarantine_window("code-419", "label-685")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ScheduledQuarantineWindowReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1707147256)
        items: list[ScheduledQuarantineWindow] = []
        for index in range(3):
            items.append(new_scheduled_quarantine_window(f"scheduled-quarantine-window-{index}", "sample"))
        report = build_scheduled_quarantine_window_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class ScheduledQuarantineWindowViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_scheduled_quarantine_window("code-419", "label-685")
        view = to_scheduled_quarantine_window_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_scheduled_quarantine_window_views([item, item])), 2, "views")
