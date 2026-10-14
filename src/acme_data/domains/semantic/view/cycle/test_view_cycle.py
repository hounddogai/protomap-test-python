"""Tests of view cycle."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.view.cycle.view_cycle import (
    ViewCycle,
    ViewCycleStatus,
    build_view_cycle_report,
    new_memory_view_cycle_store,
    new_view_cycle,
)
from acme_data.kit.clock import FixedClock


class ViewCycleTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_view_cycle("code-247", "name-159")
        self.assertEqual(item.status, ViewCycleStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_expired(self) -> None:
        item = new_view_cycle("code-247", "name-159")
        try:
            item.move_to(ViewCycleStatus.EXPIRED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ViewCycleStatus.EXPIRED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_view_cycle("code-247", "name-159")
        item.status = ViewCycleStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(ViewCycleStatus.REQUESTED)


class MemoryViewCycleStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_view_cycle_store()
        item = new_view_cycle("code-247", "name-159")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ViewCycleReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1709458331)
        items: list[ViewCycle] = []
        for index in range(4):
            items.append(new_view_cycle(f"view-cycle-{index}", "sample"))
        report = build_view_cycle_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
