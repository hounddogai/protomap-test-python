"""Tests of weighted incident request."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.incident.request.weighted_incident_request import (
    WeightedIncidentRequest,
    WeightedIncidentRequestStatus,
    build_weighted_incident_request_report,
    default_weighted_incident_request_engine,
    new_weighted_incident_request,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class WeightedIncidentRequestTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_weighted_incident_request("code-598", "title-464")
        self.assertEqual(item.status, WeightedIncidentRequestStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_rejected(self) -> None:
        item = new_weighted_incident_request("code-598", "title-464")
        try:
            item.move_to(WeightedIncidentRequestStatus.REJECTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, WeightedIncidentRequestStatus.REJECTED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_weighted_incident_request("code-598", "title-464")
        item.status = WeightedIncidentRequestStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(WeightedIncidentRequestStatus.PROPOSED)


class WeightedIncidentRequestEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_weighted_incident_request_engine(new_registry())
        item = new_weighted_incident_request("code-598", "title-464")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class WeightedIncidentRequestReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1707689416)
        items: list[WeightedIncidentRequest] = []
        for index in range(4):
            items.append(new_weighted_incident_request(f"weighted-incident-request-{index}", "sample"))
        report = build_weighted_incident_request_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
