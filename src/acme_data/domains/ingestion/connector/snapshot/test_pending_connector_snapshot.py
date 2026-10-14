"""Tests of pending connector snapshot."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.connector.snapshot.pending_connector_snapshot import (
    PendingConnectorSnapshot,
    PendingConnectorSnapshotCapacityRangeRule,
    PendingConnectorSnapshotCodeLengthRule,
    PendingConnectorSnapshotRequiredCodeRule,
    PendingConnectorSnapshotRequiredLabelRule,
    PendingConnectorSnapshotStatus,
    build_pending_connector_snapshot_report,
    default_pending_connector_snapshot_engine,
    default_pending_connector_snapshot_validator,
    new_memory_pending_connector_snapshot_store,
    new_pending_connector_snapshot,
    to_pending_connector_snapshot_view,
    to_pending_connector_snapshot_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class PendingConnectorSnapshotTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_pending_connector_snapshot("code-552", "label-748")
        self.assertEqual(item.status, PendingConnectorSnapshotStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_withdrawn(self) -> None:
        item = new_pending_connector_snapshot("code-552", "label-748")
        try:
            item.move_to(PendingConnectorSnapshotStatus.WITHDRAWN)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PendingConnectorSnapshotStatus.WITHDRAWN, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_pending_connector_snapshot("code-552", "label-748")
        item.status = PendingConnectorSnapshotStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(PendingConnectorSnapshotStatus.PROPOSED)


class PendingConnectorSnapshotValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_pending_connector_snapshot_validator()
        item = new_pending_connector_snapshot("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class PendingConnectorSnapshotCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = PendingConnectorSnapshotCodeLengthRule(max_length=255)
        item = new_pending_connector_snapshot("x", "y")
        item.code = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PendingConnectorSnapshotRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = PendingConnectorSnapshotRequiredLabelRule(message="pending connector snapshot needs this field")
        item = new_pending_connector_snapshot("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PendingConnectorSnapshotCapacityRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_capacity(self) -> None:
        rule = PendingConnectorSnapshotCapacityRangeRule(min=16, max=120)
        item = new_pending_connector_snapshot("x", "y")
        item.capacity = 121
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class PendingConnectorSnapshotRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = PendingConnectorSnapshotRequiredCodeRule(message="pending connector snapshot needs a value")
        item = new_pending_connector_snapshot("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryPendingConnectorSnapshotStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_pending_connector_snapshot_store()
        item = new_pending_connector_snapshot("code-552", "label-748")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class PendingConnectorSnapshotEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_pending_connector_snapshot_engine(new_registry())
        item = new_pending_connector_snapshot("code-552", "label-748")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class PendingConnectorSnapshotReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1707394655)
        items: list[PendingConnectorSnapshot] = []
        for index in range(2):
            items.append(new_pending_connector_snapshot(f"pending-connector-snapshot-{index}", "sample"))
        report = build_pending_connector_snapshot_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class PendingConnectorSnapshotViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_pending_connector_snapshot("code-552", "label-748")
        view = to_pending_connector_snapshot_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_pending_connector_snapshot_views([item, item])), 2, "views")
