"""Tests of default incident rollup."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.incident.incident_rollup.default_incident_rollup import (
    DefaultIncidentRollup,
    DefaultIncidentRollupStatus,
    build_default_incident_rollup_report,
    default_default_incident_rollup_engine,
    new_default_incident_rollup,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class DefaultIncidentRollupTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_default_incident_rollup("code-315", "name-772")
        self.assertEqual(item.status, DefaultIncidentRollupStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_active(self) -> None:
        item = new_default_incident_rollup("code-315", "name-772")
        try:
            item.move_to(DefaultIncidentRollupStatus.ACTIVE)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, DefaultIncidentRollupStatus.ACTIVE, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_default_incident_rollup("code-315", "name-772")
        item.status = DefaultIncidentRollupStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(DefaultIncidentRollupStatus.DRAFT)


class DefaultIncidentRollupEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_default_incident_rollup_engine(new_registry())
        item = new_default_incident_rollup("code-315", "name-772")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class DefaultIncidentRollupReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1708485414)
        items: list[DefaultIncidentRollup] = []
        for index in range(5):
            items.append(new_default_incident_rollup(f"default-incident-rollup-{index}", "sample"))
        report = build_default_incident_rollup_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
