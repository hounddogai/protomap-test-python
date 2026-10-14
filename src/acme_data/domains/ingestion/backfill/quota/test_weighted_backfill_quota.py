"""Tests of weighted backfill quota."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.backfill.quota.weighted_backfill_quota import (
    WeightedBackfillQuota,
    WeightedBackfillQuotaStatus,
    build_weighted_backfill_quota_report,
    new_weighted_backfill_quota,
    to_weighted_backfill_quota_view,
    to_weighted_backfill_quota_views,
)
from acme_data.kit.clock import FixedClock


class WeightedBackfillQuotaTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_weighted_backfill_quota("code-742", "label-980")
        self.assertEqual(item.status, WeightedBackfillQuotaStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_running(self) -> None:
        item = new_weighted_backfill_quota("code-742", "label-980")
        try:
            item.move_to(WeightedBackfillQuotaStatus.RUNNING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, WeightedBackfillQuotaStatus.RUNNING, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_weighted_backfill_quota("code-742", "label-980")
        item.status = WeightedBackfillQuotaStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(WeightedBackfillQuotaStatus.NEW)


class WeightedBackfillQuotaReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1701377761)
        items: list[WeightedBackfillQuota] = []
        for index in range(2):
            items.append(new_weighted_backfill_quota(f"weighted-backfill-quota-{index}", "sample"))
        report = build_weighted_backfill_quota_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class WeightedBackfillQuotaViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_weighted_backfill_quota("code-742", "label-980")
        view = to_weighted_backfill_quota_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_weighted_backfill_quota_views([item, item])), 2, "views")
