"""Tests of strict query plan schedule."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.query_plan.assignment.strict_query_plan_schedule import (
    StrictQueryPlanScheduleStatus,
    default_strict_query_plan_schedule_engine,
    new_strict_query_plan_schedule,
    to_strict_query_plan_schedule_view,
    to_strict_query_plan_schedule_views,
)


class StrictQueryPlanScheduleTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_strict_query_plan_schedule("code-45", "title-876")
        self.assertEqual(item.status, StrictQueryPlanScheduleStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_running(self) -> None:
        item = new_strict_query_plan_schedule("code-45", "title-876")
        try:
            item.move_to(StrictQueryPlanScheduleStatus.RUNNING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, StrictQueryPlanScheduleStatus.RUNNING, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_strict_query_plan_schedule("code-45", "title-876")
        item.status = StrictQueryPlanScheduleStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(StrictQueryPlanScheduleStatus.NEW)


class StrictQueryPlanScheduleEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_strict_query_plan_schedule_engine()
        item = new_strict_query_plan_schedule("code-45", "title-876")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class StrictQueryPlanScheduleViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_strict_query_plan_schedule("code-45", "title-876")
        view = to_strict_query_plan_schedule_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_strict_query_plan_schedule_views([item, item])), 2, "views")
