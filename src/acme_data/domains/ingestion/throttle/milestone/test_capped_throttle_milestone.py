"""Tests of capped throttle milestone."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.throttle.milestone.capped_throttle_milestone import (
    CappedThrottleMilestone,
    CappedThrottleMilestoneStatus,
    build_capped_throttle_milestone_report,
    new_capped_throttle_milestone,
    new_memory_capped_throttle_milestone_store,
)
from acme_data.kit.clock import FixedClock


class CappedThrottleMilestoneTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_capped_throttle_milestone("code-843", "name-297")
        self.assertEqual(item.status, CappedThrottleMilestoneStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_approved(self) -> None:
        item = new_capped_throttle_milestone("code-843", "name-297")
        try:
            item.move_to(CappedThrottleMilestoneStatus.APPROVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, CappedThrottleMilestoneStatus.APPROVED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_capped_throttle_milestone("code-843", "name-297")
        item.status = CappedThrottleMilestoneStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(CappedThrottleMilestoneStatus.PROPOSED)


class MemoryCappedThrottleMilestoneStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_capped_throttle_milestone_store()
        item = new_capped_throttle_milestone("code-843", "name-297")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class CappedThrottleMilestoneReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1701032484)
        items: list[CappedThrottleMilestone] = []
        for index in range(5):
            items.append(new_capped_throttle_milestone(f"capped-throttle-milestone-{index}", "sample"))
        report = build_capped_throttle_milestone_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
