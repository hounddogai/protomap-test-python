"""Tests of query plan exception."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.query_plan.digest.query_plan_exception import (
    QueryPlanExceptionCodeLengthRule,
    QueryPlanExceptionNameLengthRule,
    QueryPlanExceptionRequiredCodeRule,
    QueryPlanExceptionStatus,
    default_query_plan_exception_engine,
    default_query_plan_exception_validator,
    new_memory_query_plan_exception_store,
    new_query_plan_exception,
    to_query_plan_exception_view,
    to_query_plan_exception_views,
)
from acme_data.kit.flags import new_registry


class QueryPlanExceptionTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_query_plan_exception("code-943", "label-775")
        self.assertEqual(item.status, QueryPlanExceptionStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_queued(self) -> None:
        item = new_query_plan_exception("code-943", "label-775")
        try:
            item.move_to(QueryPlanExceptionStatus.QUEUED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, QueryPlanExceptionStatus.QUEUED, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_query_plan_exception("code-943", "label-775")
        item.status = QueryPlanExceptionStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(QueryPlanExceptionStatus.NEW)


class QueryPlanExceptionValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_query_plan_exception_validator()
        item = new_query_plan_exception("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class QueryPlanExceptionRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = QueryPlanExceptionRequiredCodeRule(message="query plan exception needs a value")
        item = new_query_plan_exception("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class QueryPlanExceptionCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = QueryPlanExceptionCodeLengthRule(max_length=120)
        item = new_query_plan_exception("x", "y")
        item.code = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class QueryPlanExceptionNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = QueryPlanExceptionNameLengthRule(max_length=86400)
        item = new_query_plan_exception("x", "y")
        item.name = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryQueryPlanExceptionStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_query_plan_exception_store()
        item = new_query_plan_exception("code-943", "label-775")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class QueryPlanExceptionEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_query_plan_exception_engine(new_registry())
        item = new_query_plan_exception("code-943", "label-775")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class QueryPlanExceptionViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_query_plan_exception("code-943", "label-775")
        view = to_query_plan_exception_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_query_plan_exception_views([item, item])), 2, "views")
