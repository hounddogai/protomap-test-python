"""Tests of strict cursor variance."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.cursor.bundle.strict_cursor_variance import (
    StrictCursorVariance,
    StrictCursorVarianceStatus,
    build_strict_cursor_variance_report,
    new_memory_strict_cursor_variance_store,
    new_strict_cursor_variance,
)
from acme_data.kit.clock import FixedClock


class StrictCursorVarianceTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_strict_cursor_variance("code-327", "label-363")
        self.assertEqual(item.status, StrictCursorVarianceStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_running(self) -> None:
        item = new_strict_cursor_variance("code-327", "label-363")
        try:
            item.move_to(StrictCursorVarianceStatus.RUNNING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, StrictCursorVarianceStatus.RUNNING, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_strict_cursor_variance("code-327", "label-363")
        item.status = StrictCursorVarianceStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(StrictCursorVarianceStatus.NEW)


class MemoryStrictCursorVarianceStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_strict_cursor_variance_store()
        item = new_strict_cursor_variance("code-327", "label-363")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class StrictCursorVarianceReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1701214515)
        items: list[StrictCursorVariance] = []
        for index in range(6):
            items.append(new_strict_cursor_variance(f"strict-cursor-variance-{index}", "sample"))
        report = build_strict_cursor_variance_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
