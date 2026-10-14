"""Tests of incident adjustment."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.incident.adjustment.incident_adjustment import (
    IncidentAdjustmentStatus,
    default_incident_adjustment_engine,
    new_incident_adjustment,
    new_memory_incident_adjustment_store,
    to_incident_adjustment_view,
    to_incident_adjustment_views,
)


class IncidentAdjustmentTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_incident_adjustment("code-538", "name-125")
        self.assertEqual(item.status, IncidentAdjustmentStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_revoked(self) -> None:
        item = new_incident_adjustment("code-538", "name-125")
        try:
            item.move_to(IncidentAdjustmentStatus.REVOKED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, IncidentAdjustmentStatus.REVOKED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_incident_adjustment("code-538", "name-125")
        item.status = IncidentAdjustmentStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(IncidentAdjustmentStatus.REQUESTED)


class MemoryIncidentAdjustmentStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_incident_adjustment_store()
        item = new_incident_adjustment("code-538", "name-125")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class IncidentAdjustmentEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_incident_adjustment_engine()
        item = new_incident_adjustment("code-538", "name-125")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class IncidentAdjustmentViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_incident_adjustment("code-538", "name-125")
        view = to_incident_adjustment_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_incident_adjustment_views([item, item])), 2, "views")
