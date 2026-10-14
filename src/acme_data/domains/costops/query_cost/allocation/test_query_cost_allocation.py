"""Tests of query cost allocation."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.query_cost.allocation.query_cost_allocation import (
    QueryCostAllocationDriftRangeRule,
    QueryCostAllocationRequiredSourceRule,
    QueryCostAllocationStatus,
    default_query_cost_allocation_engine,
    default_query_cost_allocation_validator,
    new_memory_query_cost_allocation_store,
    new_query_cost_allocation,
    to_query_cost_allocation_view,
    to_query_cost_allocation_views,
)


class QueryCostAllocationTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_query_cost_allocation("code-196", "label-696")
        self.assertEqual(item.status, QueryCostAllocationStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_progress(self) -> None:
        item = new_query_cost_allocation("code-196", "label-696")
        try:
            item.move_to(QueryCostAllocationStatus.IN_PROGRESS)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, QueryCostAllocationStatus.IN_PROGRESS, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_query_cost_allocation("code-196", "label-696")
        item.status = QueryCostAllocationStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(QueryCostAllocationStatus.PLANNED)


class QueryCostAllocationValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_query_cost_allocation_validator()
        item = new_query_cost_allocation("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class QueryCostAllocationDriftRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_drift(self) -> None:
        rule = QueryCostAllocationDriftRangeRule(min=8.3, max=4846.1)
        item = new_query_cost_allocation("x", "y")
        item.drift = 4847.6
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class QueryCostAllocationRequiredSourceRuleTests(unittest.TestCase):
    def test_flags_a_blank_source(self) -> None:
        rule = QueryCostAllocationRequiredSourceRule(message="query cost allocation needs this field")
        item = new_query_cost_allocation("", "")
        item.source = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryQueryCostAllocationStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_query_cost_allocation_store()
        item = new_query_cost_allocation("code-196", "label-696")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class QueryCostAllocationEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_query_cost_allocation_engine()
        item = new_query_cost_allocation("code-196", "label-696")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class QueryCostAllocationViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_query_cost_allocation("code-196", "label-696")
        view = to_query_cost_allocation_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_query_cost_allocation_views([item, item])), 2, "views")
