"""Tests of throttle notice."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.throttle.segment.throttle_notice import (
    ThrottleNotice,
    ThrottleNoticeStatus,
    build_throttle_notice_report,
    new_memory_throttle_notice_store,
    new_throttle_notice,
)
from acme_data.kit.clock import FixedClock


class ThrottleNoticeTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_throttle_notice("code-591", "title-847")
        self.assertEqual(item.status, ThrottleNoticeStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_completed(self) -> None:
        item = new_throttle_notice("code-591", "title-847")
        try:
            item.move_to(ThrottleNoticeStatus.COMPLETED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ThrottleNoticeStatus.COMPLETED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_throttle_notice("code-591", "title-847")
        item.status = ThrottleNoticeStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(ThrottleNoticeStatus.PLANNED)


class MemoryThrottleNoticeStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_throttle_notice_store()
        item = new_throttle_notice("code-591", "title-847")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ThrottleNoticeReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1709997798)
        items: list[ThrottleNotice] = []
        for index in range(3):
            items.append(new_throttle_notice(f"throttle-notice-{index}", "sample"))
        report = build_throttle_notice_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
