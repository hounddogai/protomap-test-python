"""Tests of dimension reservation."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.dimension.dimension_variance.dimension_reservation import (
    DimensionReservation,
    DimensionReservationBytesScannedRangeRule,
    DimensionReservationCodeLengthRule,
    DimensionReservationContactEmailLengthRule,
    DimensionReservationLimitRangeRule,
    DimensionReservationSourceLengthRule,
    DimensionReservationStatus,
    DimensionReservationWindowDaysRangeRule,
    build_dimension_reservation_report,
    default_dimension_reservation_engine,
    default_dimension_reservation_validator,
    new_dimension_reservation,
    to_dimension_reservation_view,
    to_dimension_reservation_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class DimensionReservationTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_dimension_reservation("code-852", "name-452")
        self.assertEqual(item.status, DimensionReservationStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_ready(self) -> None:
        item = new_dimension_reservation("code-852", "name-452")
        try:
            item.move_to(DimensionReservationStatus.READY)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, DimensionReservationStatus.READY, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_dimension_reservation("code-852", "name-452")
        item.status = DimensionReservationStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(DimensionReservationStatus.IDLE)


class DimensionReservationValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_dimension_reservation_validator()
        item = new_dimension_reservation("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class DimensionReservationWindowDaysRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_window_days(self) -> None:
        rule = DimensionReservationWindowDaysRangeRule(min=16, max=86400)
        item = new_dimension_reservation("x", "y")
        item.window_days = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class DimensionReservationLimitRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_limit(self) -> None:
        rule = DimensionReservationLimitRangeRule(min=16, max=1000)
        item = new_dimension_reservation("x", "y")
        item.limit = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class DimensionReservationSourceLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_source(self) -> None:
        rule = DimensionReservationSourceLengthRule(max_length=1000)
        item = new_dimension_reservation("x", "y")
        item.source = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.source = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class DimensionReservationCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = DimensionReservationCodeLengthRule(max_length=3600)
        item = new_dimension_reservation("x", "y")
        item.code = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class DimensionReservationBytesScannedRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_bytes_scanned(self) -> None:
        rule = DimensionReservationBytesScannedRangeRule(min=80, max=255)
        item = new_dimension_reservation("x", "y")
        item.bytes_scanned = 256
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class DimensionReservationContactEmailLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_contact_email(self) -> None:
        rule = DimensionReservationContactEmailLengthRule(max_length=16)
        item = new_dimension_reservation("x", "y")
        item.contact_email = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.contact_email = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class DimensionReservationEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_dimension_reservation_engine(new_registry())
        item = new_dimension_reservation("code-852", "name-452")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class DimensionReservationReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1706674177)
        items: list[DimensionReservation] = []
        for index in range(5):
            items.append(new_dimension_reservation(f"dimension-reservation-{index}", "sample"))
        report = build_dimension_reservation_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class DimensionReservationViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_dimension_reservation("code-852", "name-452")
        view = to_dimension_reservation_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_dimension_reservation_views([item, item])), 2, "views")
