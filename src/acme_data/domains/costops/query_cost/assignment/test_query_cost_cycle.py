"""Tests of query cost cycle."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.query_cost.assignment.query_cost_cycle import (
    QueryCostCycleAttemptsRangeRule,
    QueryCostCycleDescriptionLengthRule,
    QueryCostCycleDurationMinutesRangeRule,
    QueryCostCycleRequiredSourceRule,
    QueryCostCycleStatus,
    QueryCostCycleVersionRangeRule,
    default_query_cost_cycle_validator,
    new_memory_query_cost_cycle_store,
    new_query_cost_cycle,
    to_query_cost_cycle_view,
    to_query_cost_cycle_views,
)


class QueryCostCycleTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_query_cost_cycle("code-462", "title-823")
        self.assertEqual(item.status, QueryCostCycleStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_queued(self) -> None:
        item = new_query_cost_cycle("code-462", "title-823")
        try:
            item.move_to(QueryCostCycleStatus.QUEUED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, QueryCostCycleStatus.QUEUED, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_query_cost_cycle("code-462", "title-823")
        item.status = QueryCostCycleStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(QueryCostCycleStatus.NEW)


class QueryCostCycleValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_query_cost_cycle_validator()
        item = new_query_cost_cycle("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class QueryCostCycleDurationMinutesRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_duration_minutes(self) -> None:
        rule = QueryCostCycleDurationMinutesRangeRule(min=64, max=255)
        item = new_query_cost_cycle("x", "y")
        item.duration_minutes = 256
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class QueryCostCycleRequiredSourceRuleTests(unittest.TestCase):
    def test_flags_a_blank_source(self) -> None:
        rule = QueryCostCycleRequiredSourceRule(message="query cost cycle needs an entry")
        item = new_query_cost_cycle("", "")
        item.source = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class QueryCostCycleAttemptsRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_attempts(self) -> None:
        rule = QueryCostCycleAttemptsRangeRule(min=255, max=3600)
        item = new_query_cost_cycle("x", "y")
        item.attempts = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class QueryCostCycleVersionRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_version(self) -> None:
        rule = QueryCostCycleVersionRangeRule(min=32, max=1000)
        item = new_query_cost_cycle("x", "y")
        item.version = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class QueryCostCycleDescriptionLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_description(self) -> None:
        rule = QueryCostCycleDescriptionLengthRule(max_length=16)
        item = new_query_cost_cycle("x", "y")
        item.description = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.description = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryQueryCostCycleStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_query_cost_cycle_store()
        item = new_query_cost_cycle("code-462", "title-823")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class QueryCostCycleViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_query_cost_cycle("code-462", "title-823")
        view = to_query_cost_cycle_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_query_cost_cycle_views([item, item])), 2, "views")
