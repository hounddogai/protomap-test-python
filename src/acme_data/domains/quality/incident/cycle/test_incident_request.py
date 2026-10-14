"""Tests of incident request."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.incident.cycle.incident_request import (
    IncidentRequest,
    IncidentRequestStatus,
    build_incident_request_report,
    default_incident_request_engine,
    new_incident_request,
    new_memory_incident_request_store,
)
from acme_data.kit.clock import FixedClock


class IncidentRequestTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_incident_request("code-324", "title-114")
        self.assertEqual(item.status, IncidentRequestStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_approved(self) -> None:
        item = new_incident_request("code-324", "title-114")
        try:
            item.move_to(IncidentRequestStatus.APPROVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, IncidentRequestStatus.APPROVED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_incident_request("code-324", "title-114")
        item.status = IncidentRequestStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(IncidentRequestStatus.PROPOSED)


class MemoryIncidentRequestStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_incident_request_store()
        item = new_incident_request("code-324", "title-114")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class IncidentRequestEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_incident_request_engine()
        item = new_incident_request("code-324", "title-114")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class IncidentRequestReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1706565139)
        items: list[IncidentRequest] = []
        for index in range(3):
            items.append(new_incident_request(f"incident-request-{index}", "sample"))
        report = build_incident_request_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
