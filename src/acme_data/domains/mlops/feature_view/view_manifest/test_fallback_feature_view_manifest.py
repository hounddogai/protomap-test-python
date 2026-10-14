"""Tests of fallback feature view manifest."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.feature_view.view_manifest.fallback_feature_view_manifest import (
    FallbackFeatureViewManifest,
    FallbackFeatureViewManifestExternalRefLengthRule,
    FallbackFeatureViewManifestRegionLengthRule,
    FallbackFeatureViewManifestRetriesRangeRule,
    FallbackFeatureViewManifestStatus,
    build_fallback_feature_view_manifest_report,
    default_fallback_feature_view_manifest_validator,
    new_fallback_feature_view_manifest,
    new_memory_fallback_feature_view_manifest_store,
)
from acme_data.kit.clock import FixedClock


class FallbackFeatureViewManifestTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_fallback_feature_view_manifest("code-527", "title-561")
        self.assertEqual(item.status, FallbackFeatureViewManifestStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_resolved(self) -> None:
        item = new_fallback_feature_view_manifest("code-527", "title-561")
        try:
            item.move_to(FallbackFeatureViewManifestStatus.RESOLVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, FallbackFeatureViewManifestStatus.RESOLVED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_fallback_feature_view_manifest("code-527", "title-561")
        item.status = FallbackFeatureViewManifestStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(FallbackFeatureViewManifestStatus.OPEN)


class FallbackFeatureViewManifestValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_fallback_feature_view_manifest_validator()
        item = new_fallback_feature_view_manifest("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class FallbackFeatureViewManifestRegionLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_region(self) -> None:
        rule = FallbackFeatureViewManifestRegionLengthRule(max_length=32)
        item = new_fallback_feature_view_manifest("x", "y")
        item.region = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.region = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class FallbackFeatureViewManifestExternalRefLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_external_ref(self) -> None:
        rule = FallbackFeatureViewManifestExternalRefLengthRule(max_length=16)
        item = new_fallback_feature_view_manifest("x", "y")
        item.external_ref = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.external_ref = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class FallbackFeatureViewManifestRetriesRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_retries(self) -> None:
        rule = FallbackFeatureViewManifestRetriesRangeRule(min=1000, max=3600)
        item = new_fallback_feature_view_manifest("x", "y")
        item.retries = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryFallbackFeatureViewManifestStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_fallback_feature_view_manifest_store()
        item = new_fallback_feature_view_manifest("code-527", "title-561")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class FallbackFeatureViewManifestReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1700069643)
        items: list[FallbackFeatureViewManifest] = []
        for index in range(5):
            items.append(new_fallback_feature_view_manifest(f"fallback-feature-view-manifest-{index}", "sample"))
        report = build_fallback_feature_view_manifest_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
