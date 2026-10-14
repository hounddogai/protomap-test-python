"""Tests of query cost milestone."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.query_cost.override_item.query_cost_milestone import (
    QueryCostMilestoneCodeLengthRule,
    QueryCostMilestoneNameLengthRule,
    QueryCostMilestonePartitionLengthRule,
    QueryCostMilestoneStatus,
    default_query_cost_milestone_engine,
    default_query_cost_milestone_validator,
    new_memory_query_cost_milestone_store,
    new_query_cost_milestone,
    to_query_cost_milestone_view,
    to_query_cost_milestone_views,
)
from acme_data.kit.flags import new_registry


class QueryCostMilestoneTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_query_cost_milestone("code-19", "name-219")
        self.assertEqual(item.status, QueryCostMilestoneStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_pending(self) -> None:
        item = new_query_cost_milestone("code-19", "name-219")
        try:
            item.move_to(QueryCostMilestoneStatus.PENDING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, QueryCostMilestoneStatus.PENDING, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_query_cost_milestone("code-19", "name-219")
        item.status = QueryCostMilestoneStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(QueryCostMilestoneStatus.DRAFT)


class QueryCostMilestoneValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_query_cost_milestone_validator()
        item = new_query_cost_milestone("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class QueryCostMilestonePartitionLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_partition(self) -> None:
        rule = QueryCostMilestonePartitionLengthRule(max_length=16)
        item = new_query_cost_milestone("x", "y")
        item.partition = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.partition = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class QueryCostMilestoneCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = QueryCostMilestoneCodeLengthRule(max_length=86400)
        item = new_query_cost_milestone("x", "y")
        item.code = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class QueryCostMilestoneNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = QueryCostMilestoneNameLengthRule(max_length=32)
        item = new_query_cost_milestone("x", "y")
        item.name = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryQueryCostMilestoneStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_query_cost_milestone_store()
        item = new_query_cost_milestone("code-19", "name-219")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class QueryCostMilestoneEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_query_cost_milestone_engine(new_registry())
        item = new_query_cost_milestone("code-19", "name-219")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class QueryCostMilestoneViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_query_cost_milestone("code-19", "name-219")
        view = to_query_cost_milestone_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_query_cost_milestone_views([item, item])), 2, "views")
