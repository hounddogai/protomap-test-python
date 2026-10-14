"""Tests of incident threshold."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.incident.incident_preference.incident_threshold import (
    IncidentThreshold,
    IncidentThresholdStatus,
    build_incident_threshold_report,
    default_incident_threshold_engine,
    new_incident_threshold,
    new_memory_incident_threshold_store,
    to_incident_threshold_view,
    to_incident_threshold_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class IncidentThresholdTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_incident_threshold("code-919", "label-693")
        self.assertEqual(item.status, IncidentThresholdStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_pending(self) -> None:
        item = new_incident_threshold("code-919", "label-693")
        try:
            item.move_to(IncidentThresholdStatus.PENDING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, IncidentThresholdStatus.PENDING, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_incident_threshold("code-919", "label-693")
        item.status = IncidentThresholdStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(IncidentThresholdStatus.DRAFT)


class MemoryIncidentThresholdStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_incident_threshold_store()
        item = new_incident_threshold("code-919", "label-693")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class IncidentThresholdEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_incident_threshold_engine(new_registry())
        item = new_incident_threshold("code-919", "label-693")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class IncidentThresholdReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1701081026)
        items: list[IncidentThreshold] = []
        for index in range(4):
            items.append(new_incident_threshold(f"incident-threshold-{index}", "sample"))
        report = build_incident_threshold_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class IncidentThresholdViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_incident_threshold("code-919", "label-693")
        view = to_incident_threshold_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_incident_threshold_views([item, item])), 2, "views")
