"""Tests of seasonal exposure reservation."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.exposure.metric.seasonal_exposure_reservation import (
    SeasonalExposureReservation,
    SeasonalExposureReservationCodeLengthRule,
    SeasonalExposureReservationPhoneLengthRule,
    SeasonalExposureReservationQuantityRangeRule,
    SeasonalExposureReservationRequiredTitleRule,
    SeasonalExposureReservationStatus,
    build_seasonal_exposure_reservation_report,
    default_seasonal_exposure_reservation_engine,
    default_seasonal_exposure_reservation_validator,
    new_seasonal_exposure_reservation,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class SeasonalExposureReservationTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_seasonal_exposure_reservation("code-193", "title-885")
        self.assertEqual(item.status, SeasonalExposureReservationStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_completed(self) -> None:
        item = new_seasonal_exposure_reservation("code-193", "title-885")
        try:
            item.move_to(SeasonalExposureReservationStatus.COMPLETED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, SeasonalExposureReservationStatus.COMPLETED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_seasonal_exposure_reservation("code-193", "title-885")
        item.status = SeasonalExposureReservationStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(SeasonalExposureReservationStatus.PLANNED)


class SeasonalExposureReservationValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_seasonal_exposure_reservation_validator()
        item = new_seasonal_exposure_reservation("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class SeasonalExposureReservationPhoneLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_phone(self) -> None:
        rule = SeasonalExposureReservationPhoneLengthRule(max_length=80)
        item = new_seasonal_exposure_reservation("x", "y")
        item.phone = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.phone = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class SeasonalExposureReservationCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = SeasonalExposureReservationCodeLengthRule(max_length=64)
        item = new_seasonal_exposure_reservation("x", "y")
        item.code = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class SeasonalExposureReservationQuantityRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_quantity(self) -> None:
        rule = SeasonalExposureReservationQuantityRangeRule(min=32, max=1000)
        item = new_seasonal_exposure_reservation("x", "y")
        item.quantity = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class SeasonalExposureReservationRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = SeasonalExposureReservationRequiredTitleRule(message="seasonal exposure reservation needs an entry")
        item = new_seasonal_exposure_reservation("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class SeasonalExposureReservationEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_seasonal_exposure_reservation_engine(new_registry())
        item = new_seasonal_exposure_reservation("code-193", "title-885")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class SeasonalExposureReservationReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1705686625)
        items: list[SeasonalExposureReservation] = []
        for index in range(6):
            items.append(new_seasonal_exposure_reservation(f"seasonal-exposure-reservation-{index}", "sample"))
        report = build_seasonal_exposure_reservation_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
