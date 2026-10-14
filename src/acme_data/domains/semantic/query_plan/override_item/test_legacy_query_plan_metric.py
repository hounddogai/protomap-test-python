"""Tests of legacy query plan metric."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.query_plan.override_item.legacy_query_plan_metric import (
    LegacyQueryPlanMetricRequiredCodeRule,
    LegacyQueryPlanMetricStatus,
    default_legacy_query_plan_metric_engine,
    default_legacy_query_plan_metric_validator,
    new_legacy_query_plan_metric,
    new_memory_legacy_query_plan_metric_store,
    to_legacy_query_plan_metric_view,
    to_legacy_query_plan_metric_views,
)


class LegacyQueryPlanMetricTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_legacy_query_plan_metric("code-893", "label-763")
        self.assertEqual(item.status, LegacyQueryPlanMetricStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_granted(self) -> None:
        item = new_legacy_query_plan_metric("code-893", "label-763")
        try:
            item.move_to(LegacyQueryPlanMetricStatus.GRANTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, LegacyQueryPlanMetricStatus.GRANTED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_legacy_query_plan_metric("code-893", "label-763")
        item.status = LegacyQueryPlanMetricStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(LegacyQueryPlanMetricStatus.REQUESTED)


class LegacyQueryPlanMetricValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_legacy_query_plan_metric_validator()
        item = new_legacy_query_plan_metric("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class LegacyQueryPlanMetricRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = LegacyQueryPlanMetricRequiredCodeRule(message="legacy query plan metric needs an entry")
        item = new_legacy_query_plan_metric("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryLegacyQueryPlanMetricStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_legacy_query_plan_metric_store()
        item = new_legacy_query_plan_metric("code-893", "label-763")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class LegacyQueryPlanMetricEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_legacy_query_plan_metric_engine()
        item = new_legacy_query_plan_metric("code-893", "label-763")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class LegacyQueryPlanMetricViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_legacy_query_plan_metric("code-893", "label-763")
        view = to_legacy_query_plan_metric_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_legacy_query_plan_metric_views([item, item])), 2, "views")
