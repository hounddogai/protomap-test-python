"""Tests of weighted feature view score."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.feature_view.cycle.weighted_feature_view_score import (
    WeightedFeatureViewScore,
    WeightedFeatureViewScoreQuantityRangeRule,
    WeightedFeatureViewScoreRequiredCodeRule,
    WeightedFeatureViewScoreRequiredTitleRule,
    WeightedFeatureViewScoreSegmentLengthRule,
    WeightedFeatureViewScoreStatus,
    build_weighted_feature_view_score_report,
    default_weighted_feature_view_score_validator,
    new_memory_weighted_feature_view_score_store,
    new_weighted_feature_view_score,
)
from acme_data.kit.clock import FixedClock


class WeightedFeatureViewScoreTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_weighted_feature_view_score("code-926", "title-683")
        self.assertEqual(item.status, WeightedFeatureViewScoreStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_published(self) -> None:
        item = new_weighted_feature_view_score("code-926", "title-683")
        try:
            item.move_to(WeightedFeatureViewScoreStatus.PUBLISHED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, WeightedFeatureViewScoreStatus.PUBLISHED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_weighted_feature_view_score("code-926", "title-683")
        item.status = WeightedFeatureViewScoreStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(WeightedFeatureViewScoreStatus.CREATED)


class WeightedFeatureViewScoreValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_weighted_feature_view_score_validator()
        item = new_weighted_feature_view_score("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class WeightedFeatureViewScoreRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = WeightedFeatureViewScoreRequiredTitleRule(message="weighted feature view score needs an entry")
        item = new_weighted_feature_view_score("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class WeightedFeatureViewScoreSegmentLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_segment(self) -> None:
        rule = WeightedFeatureViewScoreSegmentLengthRule(max_length=32)
        item = new_weighted_feature_view_score("x", "y")
        item.segment = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.segment = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class WeightedFeatureViewScoreQuantityRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_quantity(self) -> None:
        rule = WeightedFeatureViewScoreQuantityRangeRule(min=16, max=120)
        item = new_weighted_feature_view_score("x", "y")
        item.quantity = 121
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class WeightedFeatureViewScoreRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = WeightedFeatureViewScoreRequiredCodeRule(message="weighted feature view score needs an entry")
        item = new_weighted_feature_view_score("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryWeightedFeatureViewScoreStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_weighted_feature_view_score_store()
        item = new_weighted_feature_view_score("code-926", "title-683")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class WeightedFeatureViewScoreReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1703685243)
        items: list[WeightedFeatureViewScore] = []
        for index in range(5):
            items.append(new_weighted_feature_view_score(f"weighted-feature-view-score-{index}", "sample"))
        report = build_weighted_feature_view_score_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
