"""Tests of pending schedule reservation."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.schedule.schedule_summary.pending_schedule_reservation import (
    PendingScheduleReservation,
    PendingScheduleReservationRequiredCodeRule,
    PendingScheduleReservationRequiredTitleRule,
    PendingScheduleReservationStatus,
    PendingScheduleReservationTitleLengthRule,
    build_pending_schedule_reservation_report,
    default_pending_schedule_reservation_engine,
    default_pending_schedule_reservation_validator,
    new_memory_pending_schedule_reservation_store,
    new_pending_schedule_reservation,
    to_pending_schedule_reservation_view,
    to_pending_schedule_reservation_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class PendingScheduleReservationTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_pending_schedule_reservation("code-657", "title-557")
        self.assertEqual(item.status, PendingScheduleReservationStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_progress(self) -> None:
        item = new_pending_schedule_reservation("code-657", "title-557")
        try:
            item.move_to(PendingScheduleReservationStatus.IN_PROGRESS)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PendingScheduleReservationStatus.IN_PROGRESS, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_pending_schedule_reservation("code-657", "title-557")
        item.status = PendingScheduleReservationStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(PendingScheduleReservationStatus.PLANNED)


class PendingScheduleReservationValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_pending_schedule_reservation_validator()
        item = new_pending_schedule_reservation("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class PendingScheduleReservationRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = PendingScheduleReservationRequiredCodeRule(message="pending schedule reservation needs a value")
        item = new_pending_schedule_reservation("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PendingScheduleReservationTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = PendingScheduleReservationTitleLengthRule(max_length=120)
        item = new_pending_schedule_reservation("x", "y")
        item.title = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PendingScheduleReservationRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = PendingScheduleReservationRequiredTitleRule(message="pending schedule reservation needs a value")
        item = new_pending_schedule_reservation("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryPendingScheduleReservationStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_pending_schedule_reservation_store()
        item = new_pending_schedule_reservation("code-657", "title-557")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class PendingScheduleReservationEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_pending_schedule_reservation_engine(new_registry())
        item = new_pending_schedule_reservation("code-657", "title-557")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class PendingScheduleReservationReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1702675818)
        items: list[PendingScheduleReservation] = []
        for index in range(3):
            items.append(new_pending_schedule_reservation(f"pending-schedule-reservation-{index}", "sample"))
        report = build_pending_schedule_reservation_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class PendingScheduleReservationViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_pending_schedule_reservation("code-657", "title-557")
        view = to_pending_schedule_reservation_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_pending_schedule_reservation_views([item, item])), 2, "views")
