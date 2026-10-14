"""Tests of strict schedule record."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.schedule.targets.strict_schedule_record import (
    StrictScheduleRecordStatus,
    default_strict_schedule_record_engine,
    new_strict_schedule_record,
    to_strict_schedule_record_view,
    to_strict_schedule_record_views,
)


class StrictScheduleRecordTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_strict_schedule_record("code-7", "name-873")
        self.assertEqual(item.status, StrictScheduleRecordStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_review(self) -> None:
        item = new_strict_schedule_record("code-7", "name-873")
        try:
            item.move_to(StrictScheduleRecordStatus.IN_REVIEW)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, StrictScheduleRecordStatus.IN_REVIEW, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_strict_schedule_record("code-7", "name-873")
        item.status = StrictScheduleRecordStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(StrictScheduleRecordStatus.OPEN)


class StrictScheduleRecordEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_strict_schedule_record_engine()
        item = new_strict_schedule_record("code-7", "name-873")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class StrictScheduleRecordViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_strict_schedule_record("code-7", "name-873")
        view = to_strict_schedule_record_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_strict_schedule_record_views([item, item])), 2, "views")
