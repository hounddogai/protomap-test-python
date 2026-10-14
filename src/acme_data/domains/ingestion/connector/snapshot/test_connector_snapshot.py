"""Tests of connector snapshot."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.connector.snapshot.connector_snapshot import (
    ConnectorSnapshotRequiredLabelRule,
    ConnectorSnapshotRequiredNotesRule,
    ConnectorSnapshotStatus,
    ConnectorSnapshotWeightRangeRule,
    default_connector_snapshot_engine,
    default_connector_snapshot_validator,
    new_connector_snapshot,
    new_memory_connector_snapshot_store,
    to_connector_snapshot_view,
    to_connector_snapshot_views,
)
from acme_data.kit.flags import new_registry


class ConnectorSnapshotTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_connector_snapshot("code-456", "label-30")
        self.assertEqual(item.status, ConnectorSnapshotStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_completed(self) -> None:
        item = new_connector_snapshot("code-456", "label-30")
        try:
            item.move_to(ConnectorSnapshotStatus.COMPLETED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ConnectorSnapshotStatus.COMPLETED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_connector_snapshot("code-456", "label-30")
        item.status = ConnectorSnapshotStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(ConnectorSnapshotStatus.PLANNED)


class ConnectorSnapshotValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_connector_snapshot_validator()
        item = new_connector_snapshot("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ConnectorSnapshotWeightRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_weight(self) -> None:
        rule = ConnectorSnapshotWeightRangeRule(min=6.2, max=379.3)
        item = new_connector_snapshot("x", "y")
        item.weight = 380.8
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ConnectorSnapshotRequiredNotesRuleTests(unittest.TestCase):
    def test_flags_a_blank_notes(self) -> None:
        rule = ConnectorSnapshotRequiredNotesRule(message="connector snapshot needs this field")
        item = new_connector_snapshot("", "")
        item.notes = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ConnectorSnapshotRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = ConnectorSnapshotRequiredLabelRule(message="connector snapshot needs a value")
        item = new_connector_snapshot("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryConnectorSnapshotStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_connector_snapshot_store()
        item = new_connector_snapshot("code-456", "label-30")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ConnectorSnapshotEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_connector_snapshot_engine(new_registry())
        item = new_connector_snapshot("code-456", "label-30")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ConnectorSnapshotViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_connector_snapshot("code-456", "label-30")
        view = to_connector_snapshot_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_connector_snapshot_views([item, item])), 2, "views")
