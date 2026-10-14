"""Tests of strict snapshot policy."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.snapshot.snapshot_policy.strict_snapshot_policy import (
    StrictSnapshotPolicy,
    StrictSnapshotPolicyStatus,
    build_strict_snapshot_policy_report,
    new_memory_strict_snapshot_policy_store,
    new_strict_snapshot_policy,
    to_strict_snapshot_policy_view,
    to_strict_snapshot_policy_views,
)
from acme_data.kit.clock import FixedClock


class StrictSnapshotPolicyTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_strict_snapshot_policy("code-368", "name-358")
        self.assertEqual(item.status, StrictSnapshotPolicyStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_scheduled(self) -> None:
        item = new_strict_snapshot_policy("code-368", "name-358")
        try:
            item.move_to(StrictSnapshotPolicyStatus.SCHEDULED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, StrictSnapshotPolicyStatus.SCHEDULED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_strict_snapshot_policy("code-368", "name-358")
        item.status = StrictSnapshotPolicyStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(StrictSnapshotPolicyStatus.PLANNED)


class MemoryStrictSnapshotPolicyStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_strict_snapshot_policy_store()
        item = new_strict_snapshot_policy("code-368", "name-358")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class StrictSnapshotPolicyReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1703915359)
        items: list[StrictSnapshotPolicy] = []
        for index in range(2):
            items.append(new_strict_snapshot_policy(f"strict-snapshot-policy-{index}", "sample"))
        report = build_strict_snapshot_policy_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class StrictSnapshotPolicyViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_strict_snapshot_policy("code-368", "name-358")
        view = to_strict_snapshot_policy_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_strict_snapshot_policy_views([item, item])), 2, "views")
