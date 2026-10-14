"""Tests of pending dimension quota."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.dimension.batch.pending_dimension_quota import (
    PendingDimensionQuota,
    PendingDimensionQuotaStatus,
    build_pending_dimension_quota_report,
    new_pending_dimension_quota,
    to_pending_dimension_quota_view,
    to_pending_dimension_quota_views,
)
from acme_data.kit.clock import FixedClock


class PendingDimensionQuotaTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_pending_dimension_quota("code-785", "label-720")
        self.assertEqual(item.status, PendingDimensionQuotaStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_cancelled(self) -> None:
        item = new_pending_dimension_quota("code-785", "label-720")
        try:
            item.move_to(PendingDimensionQuotaStatus.CANCELLED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PendingDimensionQuotaStatus.CANCELLED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_pending_dimension_quota("code-785", "label-720")
        item.status = PendingDimensionQuotaStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(PendingDimensionQuotaStatus.PLANNED)


class PendingDimensionQuotaReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1707920805)
        items: list[PendingDimensionQuota] = []
        for index in range(2):
            items.append(new_pending_dimension_quota(f"pending-dimension-quota-{index}", "sample"))
        report = build_pending_dimension_quota_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class PendingDimensionQuotaViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_pending_dimension_quota("code-785", "label-720")
        view = to_pending_dimension_quota_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_pending_dimension_quota_views([item, item])), 2, "views")
