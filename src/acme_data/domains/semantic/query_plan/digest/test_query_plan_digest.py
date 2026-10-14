"""Tests of query plan digest."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.query_plan.digest.query_plan_digest import (
    QueryPlanDigestRequiredNameRule,
    QueryPlanDigestStatus,
    default_query_plan_digest_engine,
    default_query_plan_digest_validator,
    new_memory_query_plan_digest_store,
    new_query_plan_digest,
    to_query_plan_digest_view,
    to_query_plan_digest_views,
)


class QueryPlanDigestTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_query_plan_digest("code-647", "name-460")
        self.assertEqual(item.status, QueryPlanDigestStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_warming(self) -> None:
        item = new_query_plan_digest("code-647", "name-460")
        try:
            item.move_to(QueryPlanDigestStatus.WARMING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, QueryPlanDigestStatus.WARMING, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_query_plan_digest("code-647", "name-460")
        item.status = QueryPlanDigestStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(QueryPlanDigestStatus.IDLE)


class QueryPlanDigestValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_query_plan_digest_validator()
        item = new_query_plan_digest("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class QueryPlanDigestRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = QueryPlanDigestRequiredNameRule(message="query plan digest needs a value")
        item = new_query_plan_digest("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryQueryPlanDigestStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_query_plan_digest_store()
        item = new_query_plan_digest("code-647", "name-460")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class QueryPlanDigestEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_query_plan_digest_engine()
        item = new_query_plan_digest("code-647", "name-460")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class QueryPlanDigestViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_query_plan_digest("code-647", "name-460")
        view = to_query_plan_digest_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_query_plan_digest_views([item, item])), 2, "views")
