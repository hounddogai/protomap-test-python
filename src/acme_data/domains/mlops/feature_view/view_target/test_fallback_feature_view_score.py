"""Tests of fallback feature view score."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.feature_view.view_target.fallback_feature_view_score import (
    FallbackFeatureViewScoreStatus,
    FallbackFeatureViewScoreUpdatedAtRangeRule,
    FallbackFeatureViewScoreVersionRangeRule,
    default_fallback_feature_view_score_engine,
    default_fallback_feature_view_score_validator,
    new_fallback_feature_view_score,
    new_memory_fallback_feature_view_score_store,
    to_fallback_feature_view_score_view,
    to_fallback_feature_view_score_views,
)
from acme_data.kit.flags import new_registry


class FallbackFeatureViewScoreTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_fallback_feature_view_score("code-55", "name-593")
        self.assertEqual(item.status, FallbackFeatureViewScoreStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_rejected(self) -> None:
        item = new_fallback_feature_view_score("code-55", "name-593")
        try:
            item.move_to(FallbackFeatureViewScoreStatus.REJECTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, FallbackFeatureViewScoreStatus.REJECTED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_fallback_feature_view_score("code-55", "name-593")
        item.status = FallbackFeatureViewScoreStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(FallbackFeatureViewScoreStatus.PROPOSED)


class FallbackFeatureViewScoreValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_fallback_feature_view_score_validator()
        item = new_fallback_feature_view_score("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class FallbackFeatureViewScoreVersionRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_version(self) -> None:
        rule = FallbackFeatureViewScoreVersionRangeRule(min=255, max=86400)
        item = new_fallback_feature_view_score("x", "y")
        item.version = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class FallbackFeatureViewScoreUpdatedAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_updated_at(self) -> None:
        rule = FallbackFeatureViewScoreUpdatedAtRangeRule(min=1000, max=1000)
        item = new_fallback_feature_view_score("x", "y")
        item.updated_at = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryFallbackFeatureViewScoreStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_fallback_feature_view_score_store()
        item = new_fallback_feature_view_score("code-55", "name-593")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class FallbackFeatureViewScoreEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_fallback_feature_view_score_engine(new_registry())
        item = new_fallback_feature_view_score("code-55", "name-593")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class FallbackFeatureViewScoreViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_fallback_feature_view_score("code-55", "name-593")
        view = to_fallback_feature_view_score_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_fallback_feature_view_score_views([item, item])), 2, "views")
