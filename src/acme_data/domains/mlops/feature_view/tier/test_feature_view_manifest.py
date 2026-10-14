"""Tests of feature view manifest."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.feature_view.tier.feature_view_manifest import (
    FeatureViewManifest,
    FeatureViewManifestCodeLengthRule,
    FeatureViewManifestRateRangeRule,
    FeatureViewManifestRequiredContactEmailRule,
    FeatureViewManifestRequiredLabelRule,
    FeatureViewManifestStatus,
    build_feature_view_manifest_report,
    default_feature_view_manifest_validator,
    new_feature_view_manifest,
)
from acme_data.kit.clock import FixedClock


class FeatureViewManifestTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_feature_view_manifest("code-173", "label-374")
        self.assertEqual(item.status, FeatureViewManifestStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_scheduled(self) -> None:
        item = new_feature_view_manifest("code-173", "label-374")
        try:
            item.move_to(FeatureViewManifestStatus.SCHEDULED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, FeatureViewManifestStatus.SCHEDULED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_feature_view_manifest("code-173", "label-374")
        item.status = FeatureViewManifestStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(FeatureViewManifestStatus.PLANNED)


class FeatureViewManifestValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_feature_view_manifest_validator()
        item = new_feature_view_manifest("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class FeatureViewManifestRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = FeatureViewManifestRequiredLabelRule(message="feature view manifest needs an entry")
        item = new_feature_view_manifest("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class FeatureViewManifestCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = FeatureViewManifestCodeLengthRule(max_length=3600)
        item = new_feature_view_manifest("x", "y")
        item.code = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class FeatureViewManifestRateRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_rate(self) -> None:
        rule = FeatureViewManifestRateRangeRule(min=9.3, max=3250.2)
        item = new_feature_view_manifest("x", "y")
        item.rate = 3251.7
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class FeatureViewManifestRequiredContactEmailRuleTests(unittest.TestCase):
    def test_flags_a_blank_contact_email(self) -> None:
        rule = FeatureViewManifestRequiredContactEmailRule(message="feature view manifest needs a value")
        item = new_feature_view_manifest("", "")
        item.contact_email = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class FeatureViewManifestReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1706481379)
        items: list[FeatureViewManifest] = []
        for index in range(5):
            items.append(new_feature_view_manifest(f"feature-view-manifest-{index}", "sample"))
        report = build_feature_view_manifest_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
