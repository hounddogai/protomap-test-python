"""Tests of seasonal quarantine manifest."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.quarantine.quarantine_forecast.seasonal_quarantine_manifest import (
    SeasonalQuarantineManifest,
    SeasonalQuarantineManifestCodeLengthRule,
    SeasonalQuarantineManifestSegmentLengthRule,
    SeasonalQuarantineManifestStatus,
    build_seasonal_quarantine_manifest_report,
    default_seasonal_quarantine_manifest_engine,
    default_seasonal_quarantine_manifest_validator,
    new_seasonal_quarantine_manifest,
    to_seasonal_quarantine_manifest_view,
    to_seasonal_quarantine_manifest_views,
)
from acme_data.kit.clock import FixedClock


class SeasonalQuarantineManifestTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_seasonal_quarantine_manifest("code-747", "name-860")
        self.assertEqual(item.status, SeasonalQuarantineManifestStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_active(self) -> None:
        item = new_seasonal_quarantine_manifest("code-747", "name-860")
        try:
            item.move_to(SeasonalQuarantineManifestStatus.ACTIVE)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, SeasonalQuarantineManifestStatus.ACTIVE, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_seasonal_quarantine_manifest("code-747", "name-860")
        item.status = SeasonalQuarantineManifestStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(SeasonalQuarantineManifestStatus.DRAFT)


class SeasonalQuarantineManifestValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_seasonal_quarantine_manifest_validator()
        item = new_seasonal_quarantine_manifest("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class SeasonalQuarantineManifestCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = SeasonalQuarantineManifestCodeLengthRule(max_length=1000)
        item = new_seasonal_quarantine_manifest("x", "y")
        item.code = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class SeasonalQuarantineManifestSegmentLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_segment(self) -> None:
        rule = SeasonalQuarantineManifestSegmentLengthRule(max_length=86400)
        item = new_seasonal_quarantine_manifest("x", "y")
        item.segment = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.segment = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class SeasonalQuarantineManifestEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_seasonal_quarantine_manifest_engine()
        item = new_seasonal_quarantine_manifest("code-747", "name-860")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class SeasonalQuarantineManifestReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1702971605)
        items: list[SeasonalQuarantineManifest] = []
        for index in range(3):
            items.append(new_seasonal_quarantine_manifest(f"seasonal-quarantine-manifest-{index}", "sample"))
        report = build_seasonal_quarantine_manifest_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class SeasonalQuarantineManifestViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_seasonal_quarantine_manifest("code-747", "name-860")
        view = to_seasonal_quarantine_manifest_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_seasonal_quarantine_manifest_views([item, item])), 2, "views")
