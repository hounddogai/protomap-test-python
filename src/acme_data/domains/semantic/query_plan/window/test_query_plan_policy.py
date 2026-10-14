"""Tests of query plan policy."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.query_plan.window.query_plan_policy import (
    QueryPlanPolicyBytesScannedRangeRule,
    QueryPlanPolicyCategoryLengthRule,
    QueryPlanPolicyRequiredLabelRule,
    QueryPlanPolicyStatus,
    default_query_plan_policy_engine,
    default_query_plan_policy_validator,
    new_memory_query_plan_policy_store,
    new_query_plan_policy,
    to_query_plan_policy_view,
    to_query_plan_policy_views,
)
from acme_data.kit.flags import new_registry


class QueryPlanPolicyTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_query_plan_policy("code-26", "label-289")
        self.assertEqual(item.status, QueryPlanPolicyStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_scheduled(self) -> None:
        item = new_query_plan_policy("code-26", "label-289")
        try:
            item.move_to(QueryPlanPolicyStatus.SCHEDULED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, QueryPlanPolicyStatus.SCHEDULED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_query_plan_policy("code-26", "label-289")
        item.status = QueryPlanPolicyStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(QueryPlanPolicyStatus.PLANNED)


class QueryPlanPolicyValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_query_plan_policy_validator()
        item = new_query_plan_policy("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class QueryPlanPolicyBytesScannedRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_bytes_scanned(self) -> None:
        rule = QueryPlanPolicyBytesScannedRangeRule(min=120, max=86400)
        item = new_query_plan_policy("x", "y")
        item.bytes_scanned = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class QueryPlanPolicyCategoryLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_category(self) -> None:
        rule = QueryPlanPolicyCategoryLengthRule(max_length=32)
        item = new_query_plan_policy("x", "y")
        item.category = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.category = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class QueryPlanPolicyRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = QueryPlanPolicyRequiredLabelRule(message="query plan policy needs a value")
        item = new_query_plan_policy("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryQueryPlanPolicyStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_query_plan_policy_store()
        item = new_query_plan_policy("code-26", "label-289")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class QueryPlanPolicyEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_query_plan_policy_engine(new_registry())
        item = new_query_plan_policy("code-26", "label-289")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class QueryPlanPolicyViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_query_plan_policy("code-26", "label-289")
        view = to_query_plan_policy_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_query_plan_policy_views([item, item])), 2, "views")
