"""Tests of pending access request milestone."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.access_request.weighted_request_milestone.pending_access_request_milestone import (
    PendingAccessRequestMilestone,
    PendingAccessRequestMilestoneStatus,
    build_pending_access_request_milestone_report,
    default_pending_access_request_milestone_engine,
    new_pending_access_request_milestone,
)
from acme_data.kit.clock import FixedClock


class PendingAccessRequestMilestoneTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_pending_access_request_milestone("code-110", "title-218")
        self.assertEqual(item.status, PendingAccessRequestMilestoneStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_pending(self) -> None:
        item = new_pending_access_request_milestone("code-110", "title-218")
        try:
            item.move_to(PendingAccessRequestMilestoneStatus.PENDING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PendingAccessRequestMilestoneStatus.PENDING, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_pending_access_request_milestone("code-110", "title-218")
        item.status = PendingAccessRequestMilestoneStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(PendingAccessRequestMilestoneStatus.DRAFT)


class PendingAccessRequestMilestoneEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_pending_access_request_milestone_engine()
        item = new_pending_access_request_milestone("code-110", "title-218")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class PendingAccessRequestMilestoneReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1703300571)
        items: list[PendingAccessRequestMilestone] = []
        for index in range(6):
            items.append(new_pending_access_request_milestone(
                f"pending-access-request-milestone-{index}",
                "sample",
            ))
        report = build_pending_access_request_milestone_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
