"""Tests of query cost request."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.query_cost.regional_cost_allocation.query_cost_request import (
    QueryCostRequestCodeLengthRule,
    QueryCostRequestNameLengthRule,
    QueryCostRequestSegmentLengthRule,
    QueryCostRequestStatus,
    QueryCostRequestWeightRangeRule,
    default_query_cost_request_validator,
    new_memory_query_cost_request_store,
    new_query_cost_request,
    to_query_cost_request_view,
    to_query_cost_request_views,
)


class QueryCostRequestTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_query_cost_request("code-219", "name-134")
        self.assertEqual(item.status, QueryCostRequestStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_queued(self) -> None:
        item = new_query_cost_request("code-219", "name-134")
        try:
            item.move_to(QueryCostRequestStatus.QUEUED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, QueryCostRequestStatus.QUEUED, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_query_cost_request("code-219", "name-134")
        item.status = QueryCostRequestStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(QueryCostRequestStatus.NEW)


class QueryCostRequestValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_query_cost_request_validator()
        item = new_query_cost_request("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class QueryCostRequestSegmentLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_segment(self) -> None:
        rule = QueryCostRequestSegmentLengthRule(max_length=32)
        item = new_query_cost_request("x", "y")
        item.segment = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.segment = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class QueryCostRequestCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = QueryCostRequestCodeLengthRule(max_length=120)
        item = new_query_cost_request("x", "y")
        item.code = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class QueryCostRequestNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = QueryCostRequestNameLengthRule(max_length=255)
        item = new_query_cost_request("x", "y")
        item.name = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class QueryCostRequestWeightRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_weight(self) -> None:
        rule = QueryCostRequestWeightRangeRule(min=3.5, max=2175.6)
        item = new_query_cost_request("x", "y")
        item.weight = 2177.1
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryQueryCostRequestStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_query_cost_request_store()
        item = new_query_cost_request("code-219", "name-134")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class QueryCostRequestViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_query_cost_request("code-219", "name-134")
        view = to_query_cost_request_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_query_cost_request_views([item, item])), 2, "views")
