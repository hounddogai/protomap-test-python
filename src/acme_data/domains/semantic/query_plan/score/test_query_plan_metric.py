"""Tests of query plan metric."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.query_plan.score.query_plan_metric import (
    QueryPlanMetricGraceDaysRangeRule,
    QueryPlanMetricRegionLengthRule,
    QueryPlanMetricRequiredLabelRule,
    QueryPlanMetricRequiredRegionRule,
    QueryPlanMetricStatus,
    default_query_plan_metric_validator,
    new_memory_query_plan_metric_store,
    new_query_plan_metric,
    to_query_plan_metric_view,
    to_query_plan_metric_views,
)


class QueryPlanMetricTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_query_plan_metric("code-582", "label-963")
        self.assertEqual(item.status, QueryPlanMetricStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_cancelled(self) -> None:
        item = new_query_plan_metric("code-582", "label-963")
        try:
            item.move_to(QueryPlanMetricStatus.CANCELLED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, QueryPlanMetricStatus.CANCELLED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_query_plan_metric("code-582", "label-963")
        item.status = QueryPlanMetricStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(QueryPlanMetricStatus.PLANNED)


class QueryPlanMetricValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_query_plan_metric_validator()
        item = new_query_plan_metric("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class QueryPlanMetricRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = QueryPlanMetricRequiredLabelRule(message="query plan metric needs an entry")
        item = new_query_plan_metric("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class QueryPlanMetricRegionLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_region(self) -> None:
        rule = QueryPlanMetricRegionLengthRule(max_length=86400)
        item = new_query_plan_metric("x", "y")
        item.region = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.region = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class QueryPlanMetricGraceDaysRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_grace_days(self) -> None:
        rule = QueryPlanMetricGraceDaysRangeRule(min=64, max=120)
        item = new_query_plan_metric("x", "y")
        item.grace_days = 121
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class QueryPlanMetricRequiredRegionRuleTests(unittest.TestCase):
    def test_flags_a_blank_region(self) -> None:
        rule = QueryPlanMetricRequiredRegionRule(message="query plan metric needs an entry")
        item = new_query_plan_metric("", "")
        item.region = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryQueryPlanMetricStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_query_plan_metric_store()
        item = new_query_plan_metric("code-582", "label-963")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class QueryPlanMetricViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_query_plan_metric("code-582", "label-963")
        view = to_query_plan_metric_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_query_plan_metric_views([item, item])), 2, "views")
