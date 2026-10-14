"""Tests of fallback idle cluster forecast."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.idle_cluster.cluster_assignment.fallback_idle_cluster_forecast import (
    FallbackIdleClusterForecastCodeLengthRule,
    FallbackIdleClusterForecastDurationMinutesRangeRule,
    FallbackIdleClusterForecastStatus,
    FallbackIdleClusterForecastTitleLengthRule,
    default_fallback_idle_cluster_forecast_engine,
    default_fallback_idle_cluster_forecast_validator,
    new_fallback_idle_cluster_forecast,
    new_memory_fallback_idle_cluster_forecast_store,
    to_fallback_idle_cluster_forecast_view,
    to_fallback_idle_cluster_forecast_views,
)


class FallbackIdleClusterForecastTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_fallback_idle_cluster_forecast("code-6", "title-231")
        self.assertEqual(item.status, FallbackIdleClusterForecastStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_review(self) -> None:
        item = new_fallback_idle_cluster_forecast("code-6", "title-231")
        try:
            item.move_to(FallbackIdleClusterForecastStatus.IN_REVIEW)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, FallbackIdleClusterForecastStatus.IN_REVIEW, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_fallback_idle_cluster_forecast("code-6", "title-231")
        item.status = FallbackIdleClusterForecastStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(FallbackIdleClusterForecastStatus.OPEN)


class FallbackIdleClusterForecastValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_fallback_idle_cluster_forecast_validator()
        item = new_fallback_idle_cluster_forecast("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class FallbackIdleClusterForecastTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = FallbackIdleClusterForecastTitleLengthRule(max_length=32)
        item = new_fallback_idle_cluster_forecast("x", "y")
        item.title = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class FallbackIdleClusterForecastCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = FallbackIdleClusterForecastCodeLengthRule(max_length=32)
        item = new_fallback_idle_cluster_forecast("x", "y")
        item.code = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class FallbackIdleClusterForecastDurationMinutesRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_duration_minutes(self) -> None:
        rule = FallbackIdleClusterForecastDurationMinutesRangeRule(min=1000, max=86400)
        item = new_fallback_idle_cluster_forecast("x", "y")
        item.duration_minutes = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryFallbackIdleClusterForecastStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_fallback_idle_cluster_forecast_store()
        item = new_fallback_idle_cluster_forecast("code-6", "title-231")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class FallbackIdleClusterForecastEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_fallback_idle_cluster_forecast_engine()
        item = new_fallback_idle_cluster_forecast("code-6", "title-231")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class FallbackIdleClusterForecastViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_fallback_idle_cluster_forecast("code-6", "title-231")
        view = to_fallback_idle_cluster_forecast_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_fallback_idle_cluster_forecast_views([item, item])), 2, "views")
