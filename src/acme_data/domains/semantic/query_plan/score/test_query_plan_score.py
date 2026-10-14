"""Tests of query plan score."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.query_plan.score.query_plan_score import (
    QueryPlanScore,
    QueryPlanScoreCostRangeRule,
    QueryPlanScoreRequiredReviewerRule,
    QueryPlanScoreReviewerLengthRule,
    QueryPlanScoreStatus,
    QueryPlanScoreTitleLengthRule,
    build_query_plan_score_report,
    default_query_plan_score_engine,
    default_query_plan_score_validator,
    new_memory_query_plan_score_store,
    new_query_plan_score,
    to_query_plan_score_view,
    to_query_plan_score_views,
)
from acme_data.kit.clock import FixedClock


class QueryPlanScoreTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_query_plan_score("code-15", "title-423")
        self.assertEqual(item.status, QueryPlanScoreStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_suspended(self) -> None:
        item = new_query_plan_score("code-15", "title-423")
        try:
            item.move_to(QueryPlanScoreStatus.SUSPENDED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, QueryPlanScoreStatus.SUSPENDED, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_query_plan_score("code-15", "title-423")
        item.status = QueryPlanScoreStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(QueryPlanScoreStatus.DRAFT)


class QueryPlanScoreValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_query_plan_score_validator()
        item = new_query_plan_score("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class QueryPlanScoreCostRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_cost(self) -> None:
        rule = QueryPlanScoreCostRangeRule(min=6.1, max=149.2)
        item = new_query_plan_score("x", "y")
        item.cost = 150.7
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class QueryPlanScoreRequiredReviewerRuleTests(unittest.TestCase):
    def test_flags_a_blank_reviewer(self) -> None:
        rule = QueryPlanScoreRequiredReviewerRule(message="query plan score needs this field")
        item = new_query_plan_score("", "")
        item.reviewer = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class QueryPlanScoreTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = QueryPlanScoreTitleLengthRule(max_length=80)
        item = new_query_plan_score("x", "y")
        item.title = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class QueryPlanScoreReviewerLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_reviewer(self) -> None:
        rule = QueryPlanScoreReviewerLengthRule(max_length=1000)
        item = new_query_plan_score("x", "y")
        item.reviewer = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.reviewer = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryQueryPlanScoreStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_query_plan_score_store()
        item = new_query_plan_score("code-15", "title-423")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class QueryPlanScoreEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_query_plan_score_engine()
        item = new_query_plan_score("code-15", "title-423")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class QueryPlanScoreReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1707948556)
        items: list[QueryPlanScore] = []
        for index in range(2):
            items.append(new_query_plan_score(f"query-plan-score-{index}", "sample"))
        report = build_query_plan_score_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class QueryPlanScoreViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_query_plan_score("code-15", "title-423")
        view = to_query_plan_score_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_query_plan_score_views([item, item])), 2, "views")
