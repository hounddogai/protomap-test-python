"""Tests of incident override."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.incident.baseline.incident_override import (
    IncidentOverrideStatus,
    default_incident_override_engine,
    new_incident_override,
    new_memory_incident_override_store,
)
from acme_data.kit.flags import new_registry


class IncidentOverrideTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_incident_override("code-118", "label-549")
        self.assertEqual(item.status, IncidentOverrideStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_reopened(self) -> None:
        item = new_incident_override("code-118", "label-549")
        try:
            item.move_to(IncidentOverrideStatus.REOPENED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, IncidentOverrideStatus.REOPENED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_incident_override("code-118", "label-549")
        item.status = IncidentOverrideStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(IncidentOverrideStatus.OPEN)


class MemoryIncidentOverrideStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_incident_override_store()
        item = new_incident_override("code-118", "label-549")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class IncidentOverrideEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_incident_override_engine(new_registry())
        item = new_incident_override("code-118", "label-549")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
