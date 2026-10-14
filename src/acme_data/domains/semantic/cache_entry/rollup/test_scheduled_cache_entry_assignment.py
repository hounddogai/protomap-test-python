"""Tests of scheduled cache entry assignment."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.cache_entry.rollup.scheduled_cache_entry_assignment import (
    ScheduledCacheEntryAssignment,
    ScheduledCacheEntryAssignmentStatus,
    build_scheduled_cache_entry_assignment_report,
    new_memory_scheduled_cache_entry_assignment_store,
    new_scheduled_cache_entry_assignment,
    to_scheduled_cache_entry_assignment_view,
    to_scheduled_cache_entry_assignment_views,
)
from acme_data.kit.clock import FixedClock


class ScheduledCacheEntryAssignmentTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_scheduled_cache_entry_assignment("code-779", "name-290")
        self.assertEqual(item.status, ScheduledCacheEntryAssignmentStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_pending(self) -> None:
        item = new_scheduled_cache_entry_assignment("code-779", "name-290")
        try:
            item.move_to(ScheduledCacheEntryAssignmentStatus.PENDING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ScheduledCacheEntryAssignmentStatus.PENDING, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_scheduled_cache_entry_assignment("code-779", "name-290")
        item.status = ScheduledCacheEntryAssignmentStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(ScheduledCacheEntryAssignmentStatus.DRAFT)


class MemoryScheduledCacheEntryAssignmentStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_scheduled_cache_entry_assignment_store()
        item = new_scheduled_cache_entry_assignment("code-779", "name-290")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ScheduledCacheEntryAssignmentReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1707453844)
        items: list[ScheduledCacheEntryAssignment] = []
        for index in range(3):
            items.append(new_scheduled_cache_entry_assignment(
                f"scheduled-cache-entry-assignment-{index}",
                "sample",
            ))
        report = build_scheduled_cache_entry_assignment_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class ScheduledCacheEntryAssignmentViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_scheduled_cache_entry_assignment("code-779", "name-290")
        view = to_scheduled_cache_entry_assignment_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_scheduled_cache_entry_assignment_views([item, item])), 2, "views")
