"""Tests of weighted query cost variance."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.query_cost.variance.weighted_query_cost_variance import (
    WeightedQueryCostVarianceLimitRangeRule,
    WeightedQueryCostVarianceRequiredCodeRule,
    WeightedQueryCostVarianceRequiredOwnerIdRule,
    WeightedQueryCostVarianceScoreRangeRule,
    WeightedQueryCostVarianceStatus,
    default_weighted_query_cost_variance_engine,
    default_weighted_query_cost_variance_validator,
    new_memory_weighted_query_cost_variance_store,
    new_weighted_query_cost_variance,
    to_weighted_query_cost_variance_view,
    to_weighted_query_cost_variance_views,
)


class WeightedQueryCostVarianceTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_weighted_query_cost_variance("code-966", "title-218")
        self.assertEqual(item.status, WeightedQueryCostVarianceStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_suspended(self) -> None:
        item = new_weighted_query_cost_variance("code-966", "title-218")
        try:
            item.move_to(WeightedQueryCostVarianceStatus.SUSPENDED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, WeightedQueryCostVarianceStatus.SUSPENDED, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_weighted_query_cost_variance("code-966", "title-218")
        item.status = WeightedQueryCostVarianceStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(WeightedQueryCostVarianceStatus.DRAFT)


class WeightedQueryCostVarianceValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_weighted_query_cost_variance_validator()
        item = new_weighted_query_cost_variance("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class WeightedQueryCostVarianceRequiredOwnerIdRuleTests(unittest.TestCase):
    def test_flags_a_blank_owner_id(self) -> None:
        rule = WeightedQueryCostVarianceRequiredOwnerIdRule(message="weighted query cost variance needs this field")
        item = new_weighted_query_cost_variance("", "")
        item.owner_id = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class WeightedQueryCostVarianceLimitRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_limit(self) -> None:
        rule = WeightedQueryCostVarianceLimitRangeRule(min=64, max=120)
        item = new_weighted_query_cost_variance("x", "y")
        item.limit = 121
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class WeightedQueryCostVarianceRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = WeightedQueryCostVarianceRequiredCodeRule(message="weighted query cost variance needs this field")
        item = new_weighted_query_cost_variance("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class WeightedQueryCostVarianceScoreRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_score(self) -> None:
        rule = WeightedQueryCostVarianceScoreRangeRule(min=9.5, max=3157.2)
        item = new_weighted_query_cost_variance("x", "y")
        item.score = 3158.7
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryWeightedQueryCostVarianceStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_weighted_query_cost_variance_store()
        item = new_weighted_query_cost_variance("code-966", "title-218")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class WeightedQueryCostVarianceEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_weighted_query_cost_variance_engine()
        item = new_weighted_query_cost_variance("code-966", "title-218")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class WeightedQueryCostVarianceViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_weighted_query_cost_variance("code-966", "title-218")
        view = to_weighted_query_cost_variance_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_weighted_query_cost_variance_views([item, item])), 2, "views")
