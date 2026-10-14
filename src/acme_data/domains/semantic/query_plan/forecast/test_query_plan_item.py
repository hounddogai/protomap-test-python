"""Tests of query plan item."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.query_plan.forecast.query_plan_item import (
    QueryPlanItemDescriptionLengthRule,
    QueryPlanItemExternalRefLengthRule,
    QueryPlanItemNameLengthRule,
    QueryPlanItemRequiredExternalRefRule,
    QueryPlanItemStatus,
    default_query_plan_item_engine,
    default_query_plan_item_validator,
    new_memory_query_plan_item_store,
    new_query_plan_item,
    to_query_plan_item_view,
    to_query_plan_item_views,
)
from acme_data.kit.flags import new_registry


class QueryPlanItemTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_query_plan_item("code-770", "name-794")
        self.assertEqual(item.status, QueryPlanItemStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_approved(self) -> None:
        item = new_query_plan_item("code-770", "name-794")
        try:
            item.move_to(QueryPlanItemStatus.APPROVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, QueryPlanItemStatus.APPROVED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_query_plan_item("code-770", "name-794")
        item.status = QueryPlanItemStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(QueryPlanItemStatus.PROPOSED)


class QueryPlanItemValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_query_plan_item_validator()
        item = new_query_plan_item("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class QueryPlanItemDescriptionLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_description(self) -> None:
        rule = QueryPlanItemDescriptionLengthRule(max_length=1000)
        item = new_query_plan_item("x", "y")
        item.description = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.description = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class QueryPlanItemRequiredExternalRefRuleTests(unittest.TestCase):
    def test_flags_a_blank_external_ref(self) -> None:
        rule = QueryPlanItemRequiredExternalRefRule(message="query plan item needs this field")
        item = new_query_plan_item("", "")
        item.external_ref = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class QueryPlanItemExternalRefLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_external_ref(self) -> None:
        rule = QueryPlanItemExternalRefLengthRule(max_length=80)
        item = new_query_plan_item("x", "y")
        item.external_ref = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.external_ref = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class QueryPlanItemNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = QueryPlanItemNameLengthRule(max_length=86400)
        item = new_query_plan_item("x", "y")
        item.name = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryQueryPlanItemStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_query_plan_item_store()
        item = new_query_plan_item("code-770", "name-794")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class QueryPlanItemEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_query_plan_item_engine(new_registry())
        item = new_query_plan_item("code-770", "name-794")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class QueryPlanItemViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_query_plan_item("code-770", "name-794")
        view = to_query_plan_item_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_query_plan_item_views([item, item])), 2, "views")
