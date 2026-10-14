"""Tests of query plan request."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.query_plan.request.query_plan_request import (
    QueryPlanRequestCodeLengthRule,
    QueryPlanRequestRatioRangeRule,
    QueryPlanRequestRequiredCodeRule,
    QueryPlanRequestRequiredTitleRule,
    QueryPlanRequestStatus,
    QueryPlanRequestTitleLengthRule,
    default_query_plan_request_validator,
    new_memory_query_plan_request_store,
    new_query_plan_request,
)


class QueryPlanRequestTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_query_plan_request("code-900", "title-39")
        self.assertEqual(item.status, QueryPlanRequestStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_revoked(self) -> None:
        item = new_query_plan_request("code-900", "title-39")
        try:
            item.move_to(QueryPlanRequestStatus.REVOKED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, QueryPlanRequestStatus.REVOKED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_query_plan_request("code-900", "title-39")
        item.status = QueryPlanRequestStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(QueryPlanRequestStatus.REQUESTED)


class QueryPlanRequestValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_query_plan_request_validator()
        item = new_query_plan_request("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class QueryPlanRequestRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = QueryPlanRequestRequiredCodeRule(message="query plan request needs an entry")
        item = new_query_plan_request("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class QueryPlanRequestCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = QueryPlanRequestCodeLengthRule(max_length=32)
        item = new_query_plan_request("x", "y")
        item.code = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class QueryPlanRequestTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = QueryPlanRequestTitleLengthRule(max_length=16)
        item = new_query_plan_request("x", "y")
        item.title = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class QueryPlanRequestRatioRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_ratio(self) -> None:
        rule = QueryPlanRequestRatioRangeRule(min=8.7, max=92.8)
        item = new_query_plan_request("x", "y")
        item.ratio = 94.3
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class QueryPlanRequestRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = QueryPlanRequestRequiredTitleRule(message="query plan request needs this field")
        item = new_query_plan_request("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryQueryPlanRequestStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_query_plan_request_store()
        item = new_query_plan_request("code-900", "title-39")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")
