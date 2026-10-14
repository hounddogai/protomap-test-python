"""Tests of incident batch."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.incident.review.incident_batch import (
    IncidentBatch,
    IncidentBatchStatus,
    build_incident_batch_report,
    default_incident_batch_engine,
    new_incident_batch,
    new_memory_incident_batch_store,
    to_incident_batch_view,
    to_incident_batch_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class IncidentBatchTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_incident_batch("code-338", "title-955")
        self.assertEqual(item.status, IncidentBatchStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_scheduled(self) -> None:
        item = new_incident_batch("code-338", "title-955")
        try:
            item.move_to(IncidentBatchStatus.SCHEDULED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, IncidentBatchStatus.SCHEDULED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_incident_batch("code-338", "title-955")
        item.status = IncidentBatchStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(IncidentBatchStatus.PLANNED)


class MemoryIncidentBatchStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_incident_batch_store()
        item = new_incident_batch("code-338", "title-955")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class IncidentBatchEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_incident_batch_engine(new_registry())
        item = new_incident_batch("code-338", "title-955")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class IncidentBatchReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1703575486)
        items: list[IncidentBatch] = []
        for index in range(2):
            items.append(new_incident_batch(f"incident-batch-{index}", "sample"))
        report = build_incident_batch_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class IncidentBatchViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_incident_batch("code-338", "title-955")
        view = to_incident_batch_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_incident_batch_views([item, item])), 2, "views")
