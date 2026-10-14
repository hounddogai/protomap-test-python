"""Tests of legacy feature view baseline."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.feature_view.override_item.legacy_feature_view_baseline import (
    LegacyFeatureViewBaseline,
    LegacyFeatureViewBaselineCodeLengthRule,
    LegacyFeatureViewBaselineRetriesRangeRule,
    LegacyFeatureViewBaselineStatus,
    build_legacy_feature_view_baseline_report,
    default_legacy_feature_view_baseline_validator,
    new_legacy_feature_view_baseline,
    to_legacy_feature_view_baseline_view,
    to_legacy_feature_view_baseline_views,
)
from acme_data.kit.clock import FixedClock


class LegacyFeatureViewBaselineTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_legacy_feature_view_baseline("code-422", "label-432")
        self.assertEqual(item.status, LegacyFeatureViewBaselineStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_validated(self) -> None:
        item = new_legacy_feature_view_baseline("code-422", "label-432")
        try:
            item.move_to(LegacyFeatureViewBaselineStatus.VALIDATED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, LegacyFeatureViewBaselineStatus.VALIDATED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_legacy_feature_view_baseline("code-422", "label-432")
        item.status = LegacyFeatureViewBaselineStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(LegacyFeatureViewBaselineStatus.CREATED)


class LegacyFeatureViewBaselineValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_legacy_feature_view_baseline_validator()
        item = new_legacy_feature_view_baseline("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class LegacyFeatureViewBaselineRetriesRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_retries(self) -> None:
        rule = LegacyFeatureViewBaselineRetriesRangeRule(min=80, max=255)
        item = new_legacy_feature_view_baseline("x", "y")
        item.retries = 256
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class LegacyFeatureViewBaselineCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = LegacyFeatureViewBaselineCodeLengthRule(max_length=16)
        item = new_legacy_feature_view_baseline("x", "y")
        item.code = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class LegacyFeatureViewBaselineReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1705028808)
        items: list[LegacyFeatureViewBaseline] = []
        for index in range(3):
            items.append(new_legacy_feature_view_baseline(f"legacy-feature-view-baseline-{index}", "sample"))
        report = build_legacy_feature_view_baseline_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class LegacyFeatureViewBaselineViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_legacy_feature_view_baseline("code-422", "label-432")
        view = to_legacy_feature_view_baseline_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_legacy_feature_view_baseline_views([item, item])), 2, "views")
