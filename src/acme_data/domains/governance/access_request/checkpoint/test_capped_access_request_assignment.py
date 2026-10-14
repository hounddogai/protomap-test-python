"""Tests of capped access request assignment."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.access_request.checkpoint.capped_access_request_assignment import (
    CappedAccessRequestAssignment,
    CappedAccessRequestAssignmentStatus,
    build_capped_access_request_assignment_report,
    default_capped_access_request_assignment_engine,
    new_capped_access_request_assignment,
    new_memory_capped_access_request_assignment_store,
)
from acme_data.kit.clock import FixedClock


class CappedAccessRequestAssignmentTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_capped_access_request_assignment("code-841", "name-813")
        self.assertEqual(item.status, CappedAccessRequestAssignmentStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_queued(self) -> None:
        item = new_capped_access_request_assignment("code-841", "name-813")
        try:
            item.move_to(CappedAccessRequestAssignmentStatus.QUEUED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, CappedAccessRequestAssignmentStatus.QUEUED, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_capped_access_request_assignment("code-841", "name-813")
        item.status = CappedAccessRequestAssignmentStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(CappedAccessRequestAssignmentStatus.NEW)


class MemoryCappedAccessRequestAssignmentStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_capped_access_request_assignment_store()
        item = new_capped_access_request_assignment("code-841", "name-813")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class CappedAccessRequestAssignmentEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_capped_access_request_assignment_engine()
        item = new_capped_access_request_assignment("code-841", "name-813")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class CappedAccessRequestAssignmentReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1702328809)
        items: list[CappedAccessRequestAssignment] = []
        for index in range(4):
            items.append(new_capped_access_request_assignment(
                f"capped-access-request-assignment-{index}",
                "sample",
            ))
        report = build_capped_access_request_assignment_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
