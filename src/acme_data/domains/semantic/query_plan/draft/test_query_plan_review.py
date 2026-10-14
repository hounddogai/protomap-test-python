"""Tests of query plan review."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.query_plan.draft.query_plan_review import (
    QueryPlanReviewStatus,
    default_query_plan_review_engine,
    new_query_plan_review,
    to_query_plan_review_view,
    to_query_plan_review_views,
)


class QueryPlanReviewTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_query_plan_review("code-236", "title-67")
        self.assertEqual(item.status, QueryPlanReviewStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_validated(self) -> None:
        item = new_query_plan_review("code-236", "title-67")
        try:
            item.move_to(QueryPlanReviewStatus.VALIDATED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, QueryPlanReviewStatus.VALIDATED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_query_plan_review("code-236", "title-67")
        item.status = QueryPlanReviewStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(QueryPlanReviewStatus.CREATED)


class QueryPlanReviewEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_query_plan_review_engine()
        item = new_query_plan_review("code-236", "title-67")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class QueryPlanReviewViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_query_plan_review("code-236", "title-67")
        view = to_query_plan_review_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_query_plan_review_views([item, item])), 2, "views")
