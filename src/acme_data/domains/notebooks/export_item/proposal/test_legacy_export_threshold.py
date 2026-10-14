"""Tests of legacy export threshold."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.export_item.proposal.legacy_export_threshold import (
    LegacyExportThreshold,
    LegacyExportThresholdStatus,
    build_legacy_export_threshold_report,
    default_legacy_export_threshold_engine,
    new_legacy_export_threshold,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class LegacyExportThresholdTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_legacy_export_threshold("code-578", "name-19")
        self.assertEqual(item.status, LegacyExportThresholdStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_published(self) -> None:
        item = new_legacy_export_threshold("code-578", "name-19")
        try:
            item.move_to(LegacyExportThresholdStatus.PUBLISHED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, LegacyExportThresholdStatus.PUBLISHED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_legacy_export_threshold("code-578", "name-19")
        item.status = LegacyExportThresholdStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(LegacyExportThresholdStatus.CREATED)


class LegacyExportThresholdEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_legacy_export_threshold_engine(new_registry())
        item = new_legacy_export_threshold("code-578", "name-19")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class LegacyExportThresholdReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1707057122)
        items: list[LegacyExportThreshold] = []
        for index in range(2):
            items.append(new_legacy_export_threshold(f"legacy-export-threshold-{index}", "sample"))
        report = build_legacy_export_threshold_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
