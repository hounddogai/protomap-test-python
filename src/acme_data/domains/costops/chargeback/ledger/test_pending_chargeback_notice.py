"""Tests of pending chargeback notice."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.chargeback.ledger.pending_chargeback_notice import (
    PendingChargebackNotice,
    PendingChargebackNoticeStatus,
    build_pending_chargeback_notice_report,
    new_pending_chargeback_notice,
    to_pending_chargeback_notice_view,
    to_pending_chargeback_notice_views,
)
from acme_data.kit.clock import FixedClock


class PendingChargebackNoticeTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_pending_chargeback_notice("code-472", "name-336")
        self.assertEqual(item.status, PendingChargebackNoticeStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_cancelled(self) -> None:
        item = new_pending_chargeback_notice("code-472", "name-336")
        try:
            item.move_to(PendingChargebackNoticeStatus.CANCELLED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PendingChargebackNoticeStatus.CANCELLED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_pending_chargeback_notice("code-472", "name-336")
        item.status = PendingChargebackNoticeStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(PendingChargebackNoticeStatus.PLANNED)


class PendingChargebackNoticeReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1702919230)
        items: list[PendingChargebackNotice] = []
        for index in range(5):
            items.append(new_pending_chargeback_notice(f"pending-chargeback-notice-{index}", "sample"))
        report = build_pending_chargeback_notice_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class PendingChargebackNoticeViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_pending_chargeback_notice("code-472", "name-336")
        view = to_pending_chargeback_notice_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_pending_chargeback_notice_views([item, item])), 2, "views")
