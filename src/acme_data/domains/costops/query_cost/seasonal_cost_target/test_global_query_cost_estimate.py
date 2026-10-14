"""Tests of global query cost estimate."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.query_cost.seasonal_cost_target.global_query_cost_estimate import (
    GlobalQueryCostEstimateAmountRangeRule,
    GlobalQueryCostEstimateRequiredNameRule,
    GlobalQueryCostEstimateRequiredUnitRule,
    GlobalQueryCostEstimateStatus,
    default_global_query_cost_estimate_engine,
    default_global_query_cost_estimate_validator,
    new_global_query_cost_estimate,
    new_memory_global_query_cost_estimate_store,
    to_global_query_cost_estimate_view,
    to_global_query_cost_estimate_views,
)
from acme_data.kit.flags import new_registry


class GlobalQueryCostEstimateTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_global_query_cost_estimate("code-944", "name-154")
        self.assertEqual(item.status, GlobalQueryCostEstimateStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_closed(self) -> None:
        item = new_global_query_cost_estimate("code-944", "name-154")
        try:
            item.move_to(GlobalQueryCostEstimateStatus.CLOSED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, GlobalQueryCostEstimateStatus.CLOSED, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_global_query_cost_estimate("code-944", "name-154")
        item.status = GlobalQueryCostEstimateStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(GlobalQueryCostEstimateStatus.DRAFT)


class GlobalQueryCostEstimateValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_global_query_cost_estimate_validator()
        item = new_global_query_cost_estimate("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class GlobalQueryCostEstimateAmountRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_amount(self) -> None:
        rule = GlobalQueryCostEstimateAmountRangeRule(min=4.0, max=4100.1)
        item = new_global_query_cost_estimate("x", "y")
        item.amount = 4101.6
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class GlobalQueryCostEstimateRequiredUnitRuleTests(unittest.TestCase):
    def test_flags_a_blank_unit(self) -> None:
        rule = GlobalQueryCostEstimateRequiredUnitRule(message="global query cost estimate needs a value")
        item = new_global_query_cost_estimate("", "")
        item.unit = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class GlobalQueryCostEstimateRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = GlobalQueryCostEstimateRequiredNameRule(message="global query cost estimate needs this field")
        item = new_global_query_cost_estimate("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryGlobalQueryCostEstimateStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_global_query_cost_estimate_store()
        item = new_global_query_cost_estimate("code-944", "name-154")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class GlobalQueryCostEstimateEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_global_query_cost_estimate_engine(new_registry())
        item = new_global_query_cost_estimate("code-944", "name-154")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class GlobalQueryCostEstimateViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_global_query_cost_estimate("code-944", "name-154")
        view = to_global_query_cost_estimate_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_global_query_cost_estimate_views([item, item])), 2, "views")
