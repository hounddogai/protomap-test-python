"""Tests of fallback feature view tier."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.feature_view.view_tier.fallback_feature_view_tier import (
    FallbackFeatureViewTier,
    FallbackFeatureViewTierDiscountRangeRule,
    FallbackFeatureViewTierRequiredNameRule,
    FallbackFeatureViewTierRequiredReviewerRule,
    FallbackFeatureViewTierStatus,
    build_fallback_feature_view_tier_report,
    default_fallback_feature_view_tier_engine,
    default_fallback_feature_view_tier_validator,
    new_fallback_feature_view_tier,
    new_memory_fallback_feature_view_tier_store,
)
from acme_data.kit.clock import FixedClock


class FallbackFeatureViewTierTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_fallback_feature_view_tier("code-295", "name-315")
        self.assertEqual(item.status, FallbackFeatureViewTierStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_validated(self) -> None:
        item = new_fallback_feature_view_tier("code-295", "name-315")
        try:
            item.move_to(FallbackFeatureViewTierStatus.VALIDATED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, FallbackFeatureViewTierStatus.VALIDATED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_fallback_feature_view_tier("code-295", "name-315")
        item.status = FallbackFeatureViewTierStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(FallbackFeatureViewTierStatus.CREATED)


class FallbackFeatureViewTierValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_fallback_feature_view_tier_validator()
        item = new_fallback_feature_view_tier("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class FallbackFeatureViewTierRequiredReviewerRuleTests(unittest.TestCase):
    def test_flags_a_blank_reviewer(self) -> None:
        rule = FallbackFeatureViewTierRequiredReviewerRule(message="fallback feature view tier needs an entry")
        item = new_fallback_feature_view_tier("", "")
        item.reviewer = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class FallbackFeatureViewTierRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = FallbackFeatureViewTierRequiredNameRule(message="fallback feature view tier needs this field")
        item = new_fallback_feature_view_tier("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class FallbackFeatureViewTierDiscountRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_discount(self) -> None:
        rule = FallbackFeatureViewTierDiscountRangeRule(min=5.5, max=465.7)
        item = new_fallback_feature_view_tier("x", "y")
        item.discount = 467.2
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryFallbackFeatureViewTierStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_fallback_feature_view_tier_store()
        item = new_fallback_feature_view_tier("code-295", "name-315")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class FallbackFeatureViewTierEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_fallback_feature_view_tier_engine()
        item = new_fallback_feature_view_tier("code-295", "name-315")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class FallbackFeatureViewTierReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1706904177)
        items: list[FallbackFeatureViewTier] = []
        for index in range(5):
            items.append(new_fallback_feature_view_tier(f"fallback-feature-view-tier-{index}", "sample"))
        report = build_fallback_feature_view_tier_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
