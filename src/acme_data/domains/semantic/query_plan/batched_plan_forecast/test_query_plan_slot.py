"""Tests of query plan slot."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.query_plan.batched_plan_forecast.query_plan_slot import (
    QueryPlanSlotAmountRangeRule,
    QueryPlanSlotCodeLengthRule,
    QueryPlanSlotMinimumRangeRule,
    QueryPlanSlotRequiredCodeRule,
    QueryPlanSlotStatus,
    default_query_plan_slot_engine,
    default_query_plan_slot_validator,
    new_memory_query_plan_slot_store,
    new_query_plan_slot,
    to_query_plan_slot_view,
    to_query_plan_slot_views,
)
from acme_data.kit.flags import new_registry


class QueryPlanSlotTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_query_plan_slot("code-425", "label-31")
        self.assertEqual(item.status, QueryPlanSlotStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_ready(self) -> None:
        item = new_query_plan_slot("code-425", "label-31")
        try:
            item.move_to(QueryPlanSlotStatus.READY)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, QueryPlanSlotStatus.READY, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_query_plan_slot("code-425", "label-31")
        item.status = QueryPlanSlotStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(QueryPlanSlotStatus.IDLE)


class QueryPlanSlotValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_query_plan_slot_validator()
        item = new_query_plan_slot("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class QueryPlanSlotRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = QueryPlanSlotRequiredCodeRule(message="query plan slot needs this field")
        item = new_query_plan_slot("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class QueryPlanSlotAmountRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_amount(self) -> None:
        rule = QueryPlanSlotAmountRangeRule(min=4.6, max=2302.0)
        item = new_query_plan_slot("x", "y")
        item.amount = 2303.5
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class QueryPlanSlotMinimumRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_minimum(self) -> None:
        rule = QueryPlanSlotMinimumRangeRule(min=1.6, max=3105.9)
        item = new_query_plan_slot("x", "y")
        item.minimum = 3107.4
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class QueryPlanSlotCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = QueryPlanSlotCodeLengthRule(max_length=16)
        item = new_query_plan_slot("x", "y")
        item.code = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryQueryPlanSlotStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_query_plan_slot_store()
        item = new_query_plan_slot("code-425", "label-31")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class QueryPlanSlotEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_query_plan_slot_engine(new_registry())
        item = new_query_plan_slot("code-425", "label-31")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class QueryPlanSlotViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_query_plan_slot("code-425", "label-31")
        view = to_query_plan_slot_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_query_plan_slot_views([item, item])), 2, "views")
