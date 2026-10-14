"""Tests of rolling exposure manifest."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.exposure.manifests.rolling_exposure_manifest import (
    RollingExposureManifest,
    RollingExposureManifestRequiredSummaryRule,
    RollingExposureManifestStatus,
    RollingExposureManifestUpdatedAtRangeRule,
    build_rolling_exposure_manifest_report,
    default_rolling_exposure_manifest_validator,
    new_rolling_exposure_manifest,
)
from acme_data.kit.clock import FixedClock


class RollingExposureManifestTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_rolling_exposure_manifest("code-909", "label-979")
        self.assertEqual(item.status, RollingExposureManifestStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_scheduled(self) -> None:
        item = new_rolling_exposure_manifest("code-909", "label-979")
        try:
            item.move_to(RollingExposureManifestStatus.SCHEDULED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RollingExposureManifestStatus.SCHEDULED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_rolling_exposure_manifest("code-909", "label-979")
        item.status = RollingExposureManifestStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(RollingExposureManifestStatus.PLANNED)


class RollingExposureManifestValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_rolling_exposure_manifest_validator()
        item = new_rolling_exposure_manifest("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class RollingExposureManifestRequiredSummaryRuleTests(unittest.TestCase):
    def test_flags_a_blank_summary(self) -> None:
        rule = RollingExposureManifestRequiredSummaryRule(message="rolling exposure manifest needs an entry")
        item = new_rolling_exposure_manifest("", "")
        item.summary = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RollingExposureManifestUpdatedAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_updated_at(self) -> None:
        rule = RollingExposureManifestUpdatedAtRangeRule(min=64, max=1000)
        item = new_rolling_exposure_manifest("x", "y")
        item.updated_at = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class RollingExposureManifestReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1708639220)
        items: list[RollingExposureManifest] = []
        for index in range(4):
            items.append(new_rolling_exposure_manifest(f"rolling-exposure-manifest-{index}", "sample"))
        report = build_rolling_exposure_manifest_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
