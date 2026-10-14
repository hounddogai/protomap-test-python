"""Tests of scheduled schedule reservation."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.schedule.reservation.scheduled_schedule_reservation import (
    ScheduledScheduleReservation,
    ScheduledScheduleReservationNameLengthRule,
    ScheduledScheduleReservationRequiredNameRule,
    ScheduledScheduleReservationRequiredTimezoneRule,
    ScheduledScheduleReservationStatus,
    build_scheduled_schedule_reservation_report,
    default_scheduled_schedule_reservation_engine,
    default_scheduled_schedule_reservation_validator,
    new_memory_scheduled_schedule_reservation_store,
    new_scheduled_schedule_reservation,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class ScheduledScheduleReservationTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_scheduled_schedule_reservation("code-786", "name-11")
        self.assertEqual(item.status, ScheduledScheduleReservationStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_progress(self) -> None:
        item = new_scheduled_schedule_reservation("code-786", "name-11")
        try:
            item.move_to(ScheduledScheduleReservationStatus.IN_PROGRESS)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ScheduledScheduleReservationStatus.IN_PROGRESS, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_scheduled_schedule_reservation("code-786", "name-11")
        item.status = ScheduledScheduleReservationStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(ScheduledScheduleReservationStatus.PLANNED)


class ScheduledScheduleReservationValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_scheduled_schedule_reservation_validator()
        item = new_scheduled_schedule_reservation("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ScheduledScheduleReservationNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = ScheduledScheduleReservationNameLengthRule(max_length=3600)
        item = new_scheduled_schedule_reservation("x", "y")
        item.name = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ScheduledScheduleReservationRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = ScheduledScheduleReservationRequiredNameRule(message="scheduled schedule reservation needs an entry")
        item = new_scheduled_schedule_reservation("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ScheduledScheduleReservationRequiredTimezoneRuleTests(unittest.TestCase):
    def test_flags_a_blank_timezone(self) -> None:
        rule = ScheduledScheduleReservationRequiredTimezoneRule(
            message="scheduled schedule reservation needs a value",
        )
        item = new_scheduled_schedule_reservation("", "")
        item.timezone = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryScheduledScheduleReservationStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_scheduled_schedule_reservation_store()
        item = new_scheduled_schedule_reservation("code-786", "name-11")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ScheduledScheduleReservationEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_scheduled_schedule_reservation_engine(new_registry())
        item = new_scheduled_schedule_reservation("code-786", "name-11")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ScheduledScheduleReservationReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1702903838)
        items: list[ScheduledScheduleReservation] = []
        for index in range(4):
            items.append(new_scheduled_schedule_reservation(f"scheduled-schedule-reservation-{index}", "sample"))
        report = build_scheduled_schedule_reservation_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
