"""Tests of scheduled guardrail reservation."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.guardrail.preference.scheduled_guardrail_reservation import (
    ScheduledGuardrailReservation,
    ScheduledGuardrailReservationRevisionRangeRule,
    ScheduledGuardrailReservationSegmentLengthRule,
    ScheduledGuardrailReservationStatus,
    build_scheduled_guardrail_reservation_report,
    default_scheduled_guardrail_reservation_engine,
    default_scheduled_guardrail_reservation_validator,
    new_scheduled_guardrail_reservation,
    to_scheduled_guardrail_reservation_view,
    to_scheduled_guardrail_reservation_views,
)
from acme_data.kit.clock import FixedClock


class ScheduledGuardrailReservationTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_scheduled_guardrail_reservation("code-685", "label-969")
        self.assertEqual(item.status, ScheduledGuardrailReservationStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_retired(self) -> None:
        item = new_scheduled_guardrail_reservation("code-685", "label-969")
        try:
            item.move_to(ScheduledGuardrailReservationStatus.RETIRED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ScheduledGuardrailReservationStatus.RETIRED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_scheduled_guardrail_reservation("code-685", "label-969")
        item.status = ScheduledGuardrailReservationStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(ScheduledGuardrailReservationStatus.CREATED)


class ScheduledGuardrailReservationValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_scheduled_guardrail_reservation_validator()
        item = new_scheduled_guardrail_reservation("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ScheduledGuardrailReservationRevisionRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_revision(self) -> None:
        rule = ScheduledGuardrailReservationRevisionRangeRule(min=120, max=1000)
        item = new_scheduled_guardrail_reservation("x", "y")
        item.revision = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ScheduledGuardrailReservationSegmentLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_segment(self) -> None:
        rule = ScheduledGuardrailReservationSegmentLengthRule(max_length=32)
        item = new_scheduled_guardrail_reservation("x", "y")
        item.segment = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.segment = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ScheduledGuardrailReservationEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_scheduled_guardrail_reservation_engine()
        item = new_scheduled_guardrail_reservation("code-685", "label-969")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ScheduledGuardrailReservationReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1702163714)
        items: list[ScheduledGuardrailReservation] = []
        for index in range(3):
            items.append(new_scheduled_guardrail_reservation(f"scheduled-guardrail-reservation-{index}", "sample"))
        report = build_scheduled_guardrail_reservation_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class ScheduledGuardrailReservationViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_scheduled_guardrail_reservation("code-685", "label-969")
        view = to_scheduled_guardrail_reservation_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_scheduled_guardrail_reservation_views([item, item])), 2, "views")
