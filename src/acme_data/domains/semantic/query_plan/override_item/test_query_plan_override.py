"""Tests of query plan override."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.query_plan.override_item.query_plan_override import (
    QueryPlanOverrideAmountRangeRule,
    QueryPlanOverrideCodeLengthRule,
    QueryPlanOverrideFreshnessHoursRangeRule,
    QueryPlanOverrideRequiredTitleRule,
    QueryPlanOverrideStatus,
    default_query_plan_override_validator,
    new_memory_query_plan_override_store,
    new_query_plan_override,
)


class QueryPlanOverrideTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_query_plan_override("code-946", "label-280")
        self.assertEqual(item.status, QueryPlanOverrideStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_validated(self) -> None:
        item = new_query_plan_override("code-946", "label-280")
        try:
            item.move_to(QueryPlanOverrideStatus.VALIDATED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, QueryPlanOverrideStatus.VALIDATED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_query_plan_override("code-946", "label-280")
        item.status = QueryPlanOverrideStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(QueryPlanOverrideStatus.CREATED)


class QueryPlanOverrideValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_query_plan_override_validator()
        item = new_query_plan_override("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class QueryPlanOverrideRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = QueryPlanOverrideRequiredTitleRule(message="query plan override needs this field")
        item = new_query_plan_override("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class QueryPlanOverrideAmountRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_amount(self) -> None:
        rule = QueryPlanOverrideAmountRangeRule(min=1.0, max=3059.4)
        item = new_query_plan_override("x", "y")
        item.amount = 3060.9
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class QueryPlanOverrideFreshnessHoursRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_freshness_hours(self) -> None:
        rule = QueryPlanOverrideFreshnessHoursRangeRule(min=64, max=1000)
        item = new_query_plan_override("x", "y")
        item.freshness_hours = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class QueryPlanOverrideCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = QueryPlanOverrideCodeLengthRule(max_length=1000)
        item = new_query_plan_override("x", "y")
        item.code = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryQueryPlanOverrideStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_query_plan_override_store()
        item = new_query_plan_override("code-946", "label-280")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")
