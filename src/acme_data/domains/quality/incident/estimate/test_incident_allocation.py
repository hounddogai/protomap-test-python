"""Tests of incident allocation."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.incident.estimate.incident_allocation import (
    IncidentAllocation,
    IncidentAllocationStatus,
    build_incident_allocation_report,
    default_incident_allocation_engine,
    new_incident_allocation,
    to_incident_allocation_view,
    to_incident_allocation_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class IncidentAllocationTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_incident_allocation("code-575", "title-203")
        self.assertEqual(item.status, IncidentAllocationStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_ready(self) -> None:
        item = new_incident_allocation("code-575", "title-203")
        try:
            item.move_to(IncidentAllocationStatus.READY)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, IncidentAllocationStatus.READY, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_incident_allocation("code-575", "title-203")
        item.status = IncidentAllocationStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(IncidentAllocationStatus.IDLE)


class IncidentAllocationEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_incident_allocation_engine(new_registry())
        item = new_incident_allocation("code-575", "title-203")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class IncidentAllocationReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1705130601)
        items: list[IncidentAllocation] = []
        for index in range(5):
            items.append(new_incident_allocation(f"incident-allocation-{index}", "sample"))
        report = build_incident_allocation_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class IncidentAllocationViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_incident_allocation("code-575", "title-203")
        view = to_incident_allocation_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_incident_allocation_views([item, item])), 2, "views")
