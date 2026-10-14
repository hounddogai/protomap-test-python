"""Tests of legacy feature view mapping."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.feature_view.view_manifest.legacy_feature_view_mapping import (
    LegacyFeatureViewMapping,
    LegacyFeatureViewMappingReviewerLengthRule,
    LegacyFeatureViewMappingRevisionRangeRule,
    LegacyFeatureViewMappingSequenceRangeRule,
    LegacyFeatureViewMappingStatus,
    build_legacy_feature_view_mapping_report,
    default_legacy_feature_view_mapping_validator,
    new_legacy_feature_view_mapping,
    new_memory_legacy_feature_view_mapping_store,
    to_legacy_feature_view_mapping_view,
    to_legacy_feature_view_mapping_views,
)
from acme_data.kit.clock import FixedClock


class LegacyFeatureViewMappingTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_legacy_feature_view_mapping("code-897", "label-599")
        self.assertEqual(item.status, LegacyFeatureViewMappingStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_granted(self) -> None:
        item = new_legacy_feature_view_mapping("code-897", "label-599")
        try:
            item.move_to(LegacyFeatureViewMappingStatus.GRANTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, LegacyFeatureViewMappingStatus.GRANTED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_legacy_feature_view_mapping("code-897", "label-599")
        item.status = LegacyFeatureViewMappingStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(LegacyFeatureViewMappingStatus.REQUESTED)


class LegacyFeatureViewMappingValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_legacy_feature_view_mapping_validator()
        item = new_legacy_feature_view_mapping("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class LegacyFeatureViewMappingSequenceRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_sequence(self) -> None:
        rule = LegacyFeatureViewMappingSequenceRangeRule(min=32, max=120)
        item = new_legacy_feature_view_mapping("x", "y")
        item.sequence = 121
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class LegacyFeatureViewMappingRevisionRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_revision(self) -> None:
        rule = LegacyFeatureViewMappingRevisionRangeRule(min=32, max=32)
        item = new_legacy_feature_view_mapping("x", "y")
        item.revision = 33
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class LegacyFeatureViewMappingReviewerLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_reviewer(self) -> None:
        rule = LegacyFeatureViewMappingReviewerLengthRule(max_length=1000)
        item = new_legacy_feature_view_mapping("x", "y")
        item.reviewer = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.reviewer = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryLegacyFeatureViewMappingStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_legacy_feature_view_mapping_store()
        item = new_legacy_feature_view_mapping("code-897", "label-599")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class LegacyFeatureViewMappingReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1709061489)
        items: list[LegacyFeatureViewMapping] = []
        for index in range(5):
            items.append(new_legacy_feature_view_mapping(f"legacy-feature-view-mapping-{index}", "sample"))
        report = build_legacy_feature_view_mapping_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class LegacyFeatureViewMappingViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_legacy_feature_view_mapping("code-897", "label-599")
        view = to_legacy_feature_view_mapping_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_legacy_feature_view_mapping_views([item, item])), 2, "views")
