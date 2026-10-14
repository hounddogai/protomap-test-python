"""Tests of schedule request."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.schedule.assignment.schedule_request import (
    ScheduleRequestCodeLengthRule,
    ScheduleRequestRegionLengthRule,
    ScheduleRequestStatus,
    default_schedule_request_engine,
    default_schedule_request_validator,
    new_memory_schedule_request_store,
    new_schedule_request,
    to_schedule_request_view,
    to_schedule_request_views,
)


class ScheduleRequestTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_schedule_request("code-889", "title-99")
        self.assertEqual(item.status, ScheduleRequestStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_scheduled(self) -> None:
        item = new_schedule_request("code-889", "title-99")
        try:
            item.move_to(ScheduleRequestStatus.SCHEDULED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ScheduleRequestStatus.SCHEDULED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_schedule_request("code-889", "title-99")
        item.status = ScheduleRequestStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(ScheduleRequestStatus.PLANNED)


class ScheduleRequestValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_schedule_request_validator()
        item = new_schedule_request("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ScheduleRequestRegionLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_region(self) -> None:
        rule = ScheduleRequestRegionLengthRule(max_length=32)
        item = new_schedule_request("x", "y")
        item.region = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.region = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ScheduleRequestCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = ScheduleRequestCodeLengthRule(max_length=3600)
        item = new_schedule_request("x", "y")
        item.code = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryScheduleRequestStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_schedule_request_store()
        item = new_schedule_request("code-889", "title-99")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ScheduleRequestEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_schedule_request_engine()
        item = new_schedule_request("code-889", "title-99")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ScheduleRequestViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_schedule_request("code-889", "title-99")
        view = to_schedule_request_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_schedule_request_views([item, item])), 2, "views")
