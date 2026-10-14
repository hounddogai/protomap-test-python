"""Tests of pending query plan score."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.query_plan.tier.pending_query_plan_score import (
    PendingQueryPlanScoreStatus,
    default_pending_query_plan_score_engine,
    new_pending_query_plan_score,
    to_pending_query_plan_score_view,
    to_pending_query_plan_score_views,
)
from acme_data.kit.flags import new_registry


class PendingQueryPlanScoreTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_pending_query_plan_score("code-449", "label-46")
        self.assertEqual(item.status, PendingQueryPlanScoreStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_draining(self) -> None:
        item = new_pending_query_plan_score("code-449", "label-46")
        try:
            item.move_to(PendingQueryPlanScoreStatus.DRAINING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PendingQueryPlanScoreStatus.DRAINING, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_pending_query_plan_score("code-449", "label-46")
        item.status = PendingQueryPlanScoreStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(PendingQueryPlanScoreStatus.IDLE)


class PendingQueryPlanScoreEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_pending_query_plan_score_engine(new_registry())
        item = new_pending_query_plan_score("code-449", "label-46")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class PendingQueryPlanScoreViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_pending_query_plan_score("code-449", "label-46")
        view = to_pending_query_plan_score_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_pending_query_plan_score_views([item, item])), 2, "views")
