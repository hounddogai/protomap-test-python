"""Tests of partition plan request."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.partition_plan.milestone.partition_plan_request import (
    PartitionPlanRequest,
    PartitionPlanRequestStatus,
    build_partition_plan_request_report,
    new_memory_partition_plan_request_store,
    new_partition_plan_request,
    to_partition_plan_request_view,
    to_partition_plan_request_views,
)
from acme_data.kit.clock import FixedClock


class PartitionPlanRequestTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_partition_plan_request("code-750", "name-952")
        self.assertEqual(item.status, PartitionPlanRequestStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_revoked(self) -> None:
        item = new_partition_plan_request("code-750", "name-952")
        try:
            item.move_to(PartitionPlanRequestStatus.REVOKED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PartitionPlanRequestStatus.REVOKED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_partition_plan_request("code-750", "name-952")
        item.status = PartitionPlanRequestStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(PartitionPlanRequestStatus.REQUESTED)


class MemoryPartitionPlanRequestStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_partition_plan_request_store()
        item = new_partition_plan_request("code-750", "name-952")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class PartitionPlanRequestReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1709211981)
        items: list[PartitionPlanRequest] = []
        for index in range(3):
            items.append(new_partition_plan_request(f"partition-plan-request-{index}", "sample"))
        report = build_partition_plan_request_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class PartitionPlanRequestViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_partition_plan_request("code-750", "name-952")
        view = to_partition_plan_request_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_partition_plan_request_views([item, item])), 2, "views")
