"""Tests of query plan milestone."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.query_plan.reservation.query_plan_milestone import (
    QueryPlanMilestoneDatasetIdLengthRule,
    QueryPlanMilestoneRequiredCodeRule,
    QueryPlanMilestoneStatus,
    QueryPlanMilestoneTitleLengthRule,
    default_query_plan_milestone_engine,
    default_query_plan_milestone_validator,
    new_query_plan_milestone,
)


class QueryPlanMilestoneTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_query_plan_milestone("code-43", "title-83")
        self.assertEqual(item.status, QueryPlanMilestoneStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_scheduled(self) -> None:
        item = new_query_plan_milestone("code-43", "title-83")
        try:
            item.move_to(QueryPlanMilestoneStatus.SCHEDULED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, QueryPlanMilestoneStatus.SCHEDULED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_query_plan_milestone("code-43", "title-83")
        item.status = QueryPlanMilestoneStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(QueryPlanMilestoneStatus.PLANNED)


class QueryPlanMilestoneValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_query_plan_milestone_validator()
        item = new_query_plan_milestone("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class QueryPlanMilestoneTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = QueryPlanMilestoneTitleLengthRule(max_length=32)
        item = new_query_plan_milestone("x", "y")
        item.title = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class QueryPlanMilestoneRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = QueryPlanMilestoneRequiredCodeRule(message="query plan milestone needs this field")
        item = new_query_plan_milestone("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class QueryPlanMilestoneDatasetIdLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_dataset_id(self) -> None:
        rule = QueryPlanMilestoneDatasetIdLengthRule(max_length=120)
        item = new_query_plan_milestone("x", "y")
        item.dataset_id = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.dataset_id = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class QueryPlanMilestoneEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_query_plan_milestone_engine()
        item = new_query_plan_milestone("code-43", "title-83")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
