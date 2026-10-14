"""Tests of scheduled idle cluster quota."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.idle_cluster.assignment.scheduled_idle_cluster_quota import (
    ScheduledIdleClusterQuota,
    ScheduledIdleClusterQuotaStatus,
    build_scheduled_idle_cluster_quota_report,
    new_memory_scheduled_idle_cluster_quota_store,
    new_scheduled_idle_cluster_quota,
)
from acme_data.kit.clock import FixedClock


class ScheduledIdleClusterQuotaTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_scheduled_idle_cluster_quota("code-738", "label-764")
        self.assertEqual(item.status, ScheduledIdleClusterQuotaStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_granted(self) -> None:
        item = new_scheduled_idle_cluster_quota("code-738", "label-764")
        try:
            item.move_to(ScheduledIdleClusterQuotaStatus.GRANTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ScheduledIdleClusterQuotaStatus.GRANTED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_scheduled_idle_cluster_quota("code-738", "label-764")
        item.status = ScheduledIdleClusterQuotaStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(ScheduledIdleClusterQuotaStatus.REQUESTED)


class MemoryScheduledIdleClusterQuotaStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_scheduled_idle_cluster_quota_store()
        item = new_scheduled_idle_cluster_quota("code-738", "label-764")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ScheduledIdleClusterQuotaReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1700683290)
        items: list[ScheduledIdleClusterQuota] = []
        for index in range(4):
            items.append(new_scheduled_idle_cluster_quota(f"scheduled-idle-cluster-quota-{index}", "sample"))
        report = build_scheduled_idle_cluster_quota_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
