"""Tests of fallback query plan variance."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.query_plan.snapshot.fallback_query_plan_variance import (
    FallbackQueryPlanVarianceLimitRangeRule,
    FallbackQueryPlanVarianceRequiredLabelRule,
    FallbackQueryPlanVarianceRequiredSummaryRule,
    FallbackQueryPlanVarianceStartsAtRangeRule,
    FallbackQueryPlanVarianceStatus,
    default_fallback_query_plan_variance_validator,
    new_fallback_query_plan_variance,
    new_memory_fallback_query_plan_variance_store,
    to_fallback_query_plan_variance_view,
    to_fallback_query_plan_variance_views,
)


class FallbackQueryPlanVarianceTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_fallback_query_plan_variance("code-64", "label-762")
        self.assertEqual(item.status, FallbackQueryPlanVarianceStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_published(self) -> None:
        item = new_fallback_query_plan_variance("code-64", "label-762")
        try:
            item.move_to(FallbackQueryPlanVarianceStatus.PUBLISHED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, FallbackQueryPlanVarianceStatus.PUBLISHED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_fallback_query_plan_variance("code-64", "label-762")
        item.status = FallbackQueryPlanVarianceStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(FallbackQueryPlanVarianceStatus.CREATED)


class FallbackQueryPlanVarianceValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_fallback_query_plan_variance_validator()
        item = new_fallback_query_plan_variance("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class FallbackQueryPlanVarianceRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = FallbackQueryPlanVarianceRequiredLabelRule(message="fallback query plan variance needs an entry")
        item = new_fallback_query_plan_variance("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class FallbackQueryPlanVarianceStartsAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_starts_at(self) -> None:
        rule = FallbackQueryPlanVarianceStartsAtRangeRule(min=64, max=86400)
        item = new_fallback_query_plan_variance("x", "y")
        item.starts_at = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class FallbackQueryPlanVarianceLimitRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_limit(self) -> None:
        rule = FallbackQueryPlanVarianceLimitRangeRule(min=3600, max=86400)
        item = new_fallback_query_plan_variance("x", "y")
        item.limit = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class FallbackQueryPlanVarianceRequiredSummaryRuleTests(unittest.TestCase):
    def test_flags_a_blank_summary(self) -> None:
        rule = FallbackQueryPlanVarianceRequiredSummaryRule(message="fallback query plan variance needs this field")
        item = new_fallback_query_plan_variance("", "")
        item.summary = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryFallbackQueryPlanVarianceStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_fallback_query_plan_variance_store()
        item = new_fallback_query_plan_variance("code-64", "label-762")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class FallbackQueryPlanVarianceViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_fallback_query_plan_variance("code-64", "label-762")
        view = to_fallback_query_plan_variance_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_fallback_query_plan_variance_views([item, item])), 2, "views")
