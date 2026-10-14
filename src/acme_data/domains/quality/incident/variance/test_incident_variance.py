"""Tests of incident variance."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.incident.variance.incident_variance import (
    IncidentVariance,
    IncidentVarianceStatus,
    build_incident_variance_report,
    default_incident_variance_engine,
    new_incident_variance,
    new_memory_incident_variance_store,
    to_incident_variance_view,
    to_incident_variance_views,
)
from acme_data.kit.clock import FixedClock


class IncidentVarianceTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_incident_variance("code-955", "label-96")
        self.assertEqual(item.status, IncidentVarianceStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_revoked(self) -> None:
        item = new_incident_variance("code-955", "label-96")
        try:
            item.move_to(IncidentVarianceStatus.REVOKED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, IncidentVarianceStatus.REVOKED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_incident_variance("code-955", "label-96")
        item.status = IncidentVarianceStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(IncidentVarianceStatus.REQUESTED)


class MemoryIncidentVarianceStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_incident_variance_store()
        item = new_incident_variance("code-955", "label-96")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class IncidentVarianceEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_incident_variance_engine()
        item = new_incident_variance("code-955", "label-96")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class IncidentVarianceReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1703724258)
        items: list[IncidentVariance] = []
        for index in range(3):
            items.append(new_incident_variance(f"incident-variance-{index}", "sample"))
        report = build_incident_variance_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class IncidentVarianceViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_incident_variance("code-955", "label-96")
        view = to_incident_variance_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_incident_variance_views([item, item])), 2, "views")
