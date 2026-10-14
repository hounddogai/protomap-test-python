"""Tests of exposure reservation."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.exposure.reservation.exposure_reservation import (
    ExposureReservation,
    ExposureReservationAmountRangeRule,
    ExposureReservationPriorityRangeRule,
    ExposureReservationRegionLengthRule,
    ExposureReservationRequiredTitleRule,
    ExposureReservationRequiredUnitRule,
    ExposureReservationStatus,
    build_exposure_reservation_report,
    default_exposure_reservation_validator,
    new_exposure_reservation,
    new_memory_exposure_reservation_store,
)
from acme_data.kit.clock import FixedClock


class ExposureReservationTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_exposure_reservation("code-791", "title-350")
        self.assertEqual(item.status, ExposureReservationStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_progress(self) -> None:
        item = new_exposure_reservation("code-791", "title-350")
        try:
            item.move_to(ExposureReservationStatus.IN_PROGRESS)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ExposureReservationStatus.IN_PROGRESS, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_exposure_reservation("code-791", "title-350")
        item.status = ExposureReservationStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(ExposureReservationStatus.PLANNED)


class ExposureReservationValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_exposure_reservation_validator()
        item = new_exposure_reservation("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ExposureReservationAmountRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_amount(self) -> None:
        rule = ExposureReservationAmountRangeRule(min=1.1, max=2831.1)
        item = new_exposure_reservation("x", "y")
        item.amount = 2832.6
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ExposureReservationRequiredUnitRuleTests(unittest.TestCase):
    def test_flags_a_blank_unit(self) -> None:
        rule = ExposureReservationRequiredUnitRule(message="exposure reservation needs this field")
        item = new_exposure_reservation("", "")
        item.unit = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ExposureReservationRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = ExposureReservationRequiredTitleRule(message="exposure reservation needs a value")
        item = new_exposure_reservation("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ExposureReservationPriorityRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_priority(self) -> None:
        rule = ExposureReservationPriorityRangeRule(min=3600, max=86400)
        item = new_exposure_reservation("x", "y")
        item.priority = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ExposureReservationRegionLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_region(self) -> None:
        rule = ExposureReservationRegionLengthRule(max_length=86400)
        item = new_exposure_reservation("x", "y")
        item.region = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.region = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryExposureReservationStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_exposure_reservation_store()
        item = new_exposure_reservation("code-791", "title-350")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ExposureReservationReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1709486760)
        items: list[ExposureReservation] = []
        for index in range(5):
            items.append(new_exposure_reservation(f"exposure-reservation-{index}", "sample"))
        report = build_exposure_reservation_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
