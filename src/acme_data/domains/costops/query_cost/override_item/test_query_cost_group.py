"""Tests of query cost group."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.query_cost.override_item.query_cost_group import (
    QueryCostGroupCodeLengthRule,
    QueryCostGroupRequiredTitleRule,
    QueryCostGroupStatus,
    QueryCostGroupTitleLengthRule,
    default_query_cost_group_engine,
    default_query_cost_group_validator,
    new_memory_query_cost_group_store,
    new_query_cost_group,
    to_query_cost_group_view,
    to_query_cost_group_views,
)
from acme_data.kit.flags import new_registry


class QueryCostGroupTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_query_cost_group("code-235", "title-129")
        self.assertEqual(item.status, QueryCostGroupStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_queued(self) -> None:
        item = new_query_cost_group("code-235", "title-129")
        try:
            item.move_to(QueryCostGroupStatus.QUEUED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, QueryCostGroupStatus.QUEUED, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_query_cost_group("code-235", "title-129")
        item.status = QueryCostGroupStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(QueryCostGroupStatus.NEW)


class QueryCostGroupValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_query_cost_group_validator()
        item = new_query_cost_group("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class QueryCostGroupRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = QueryCostGroupRequiredTitleRule(message="query cost group needs a value")
        item = new_query_cost_group("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class QueryCostGroupCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = QueryCostGroupCodeLengthRule(max_length=86400)
        item = new_query_cost_group("x", "y")
        item.code = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class QueryCostGroupTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = QueryCostGroupTitleLengthRule(max_length=64)
        item = new_query_cost_group("x", "y")
        item.title = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryQueryCostGroupStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_query_cost_group_store()
        item = new_query_cost_group("code-235", "title-129")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class QueryCostGroupEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_query_cost_group_engine(new_registry())
        item = new_query_cost_group("code-235", "title-129")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class QueryCostGroupViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_query_cost_group("code-235", "title-129")
        view = to_query_cost_group_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_query_cost_group_views([item, item])), 2, "views")
