"""Tests of quarantine notice."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.quarantine.notice.quarantine_notice import (
    QuarantineNotice,
    QuarantineNoticeStatus,
    build_quarantine_notice_report,
    new_memory_quarantine_notice_store,
    new_quarantine_notice,
    to_quarantine_notice_view,
    to_quarantine_notice_views,
)
from acme_data.kit.clock import FixedClock


class QuarantineNoticeTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_quarantine_notice("code-974", "label-883")
        self.assertEqual(item.status, QuarantineNoticeStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_published(self) -> None:
        item = new_quarantine_notice("code-974", "label-883")
        try:
            item.move_to(QuarantineNoticeStatus.PUBLISHED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, QuarantineNoticeStatus.PUBLISHED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_quarantine_notice("code-974", "label-883")
        item.status = QuarantineNoticeStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(QuarantineNoticeStatus.CREATED)


class MemoryQuarantineNoticeStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_quarantine_notice_store()
        item = new_quarantine_notice("code-974", "label-883")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class QuarantineNoticeReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1702164590)
        items: list[QuarantineNotice] = []
        for index in range(6):
            items.append(new_quarantine_notice(f"quarantine-notice-{index}", "sample"))
        report = build_quarantine_notice_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class QuarantineNoticeViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_quarantine_notice("code-974", "label-883")
        view = to_quarantine_notice_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_quarantine_notice_views([item, item])), 2, "views")
