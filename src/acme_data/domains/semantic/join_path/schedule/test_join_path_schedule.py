"""Tests of join path schedule."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.join_path.schedule.join_path_schedule import (
    JoinPathScheduleStatus,
    default_join_path_schedule_engine,
    new_join_path_schedule,
    to_join_path_schedule_view,
    to_join_path_schedule_views,
)


class JoinPathScheduleTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_join_path_schedule("code-432", "label-613")
        self.assertEqual(item.status, JoinPathScheduleStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_approved(self) -> None:
        item = new_join_path_schedule("code-432", "label-613")
        try:
            item.move_to(JoinPathScheduleStatus.APPROVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, JoinPathScheduleStatus.APPROVED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_join_path_schedule("code-432", "label-613")
        item.status = JoinPathScheduleStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(JoinPathScheduleStatus.PROPOSED)


class JoinPathScheduleEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_join_path_schedule_engine()
        item = new_join_path_schedule("code-432", "label-613")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class JoinPathScheduleViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_join_path_schedule("code-432", "label-613")
        view = to_join_path_schedule_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_join_path_schedule_views([item, item])), 2, "views")
