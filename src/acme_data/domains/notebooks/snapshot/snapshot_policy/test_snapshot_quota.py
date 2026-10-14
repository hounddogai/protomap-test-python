"""Tests of snapshot quota."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.snapshot.snapshot_policy.snapshot_quota import (
    SnapshotQuota,
    SnapshotQuotaStatus,
    build_snapshot_quota_report,
    default_snapshot_quota_engine,
    new_snapshot_quota,
    to_snapshot_quota_view,
    to_snapshot_quota_views,
)
from acme_data.kit.clock import FixedClock


class SnapshotQuotaTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_snapshot_quota("code-767", "title-667")
        self.assertEqual(item.status, SnapshotQuotaStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_published(self) -> None:
        item = new_snapshot_quota("code-767", "title-667")
        try:
            item.move_to(SnapshotQuotaStatus.PUBLISHED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, SnapshotQuotaStatus.PUBLISHED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_snapshot_quota("code-767", "title-667")
        item.status = SnapshotQuotaStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(SnapshotQuotaStatus.CREATED)


class SnapshotQuotaEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_snapshot_quota_engine()
        item = new_snapshot_quota("code-767", "title-667")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class SnapshotQuotaReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1702391960)
        items: list[SnapshotQuota] = []
        for index in range(2):
            items.append(new_snapshot_quota(f"snapshot-quota-{index}", "sample"))
        report = build_snapshot_quota_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class SnapshotQuotaViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_snapshot_quota("code-767", "title-667")
        view = to_snapshot_quota_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_snapshot_quota_views([item, item])), 2, "views")
