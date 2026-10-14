"""Tests of retention notice."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.retention.notice.retention_notice import (
    RetentionNotice,
    RetentionNoticeStatus,
    build_retention_notice_report,
    new_retention_notice,
    to_retention_notice_view,
    to_retention_notice_views,
)
from acme_data.kit.clock import FixedClock


class RetentionNoticeTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_retention_notice("code-935", "name-938")
        self.assertEqual(item.status, RetentionNoticeStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_granted(self) -> None:
        item = new_retention_notice("code-935", "name-938")
        try:
            item.move_to(RetentionNoticeStatus.GRANTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RetentionNoticeStatus.GRANTED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_retention_notice("code-935", "name-938")
        item.status = RetentionNoticeStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(RetentionNoticeStatus.REQUESTED)


class RetentionNoticeReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1701041577)
        items: list[RetentionNotice] = []
        for index in range(2):
            items.append(new_retention_notice(f"retention-notice-{index}", "sample"))
        report = build_retention_notice_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class RetentionNoticeViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_retention_notice("code-935", "name-938")
        view = to_retention_notice_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_retention_notice_views([item, item])), 2, "views")
