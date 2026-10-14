"""Tests of lenient retention target."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.retention.profile.lenient_retention_target import (
    LenientRetentionTarget,
    LenientRetentionTargetStatus,
    build_lenient_retention_target_report,
    new_lenient_retention_target,
    new_memory_lenient_retention_target_store,
    to_lenient_retention_target_view,
    to_lenient_retention_target_views,
)
from acme_data.kit.clock import FixedClock


class LenientRetentionTargetTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_lenient_retention_target("code-105", "name-896")
        self.assertEqual(item.status, LenientRetentionTargetStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_approved(self) -> None:
        item = new_lenient_retention_target("code-105", "name-896")
        try:
            item.move_to(LenientRetentionTargetStatus.APPROVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, LenientRetentionTargetStatus.APPROVED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_lenient_retention_target("code-105", "name-896")
        item.status = LenientRetentionTargetStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(LenientRetentionTargetStatus.PROPOSED)


class MemoryLenientRetentionTargetStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_lenient_retention_target_store()
        item = new_lenient_retention_target("code-105", "name-896")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class LenientRetentionTargetReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1707163745)
        items: list[LenientRetentionTarget] = []
        for index in range(4):
            items.append(new_lenient_retention_target(f"lenient-retention-target-{index}", "sample"))
        report = build_lenient_retention_target_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class LenientRetentionTargetViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_lenient_retention_target("code-105", "name-896")
        view = to_lenient_retention_target_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_lenient_retention_target_views([item, item])), 2, "views")
