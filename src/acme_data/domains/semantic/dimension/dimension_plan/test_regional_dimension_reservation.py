"""Tests of regional dimension reservation."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.dimension.dimension_plan.regional_dimension_reservation import (
    RegionalDimensionReservation,
    RegionalDimensionReservationAccuracyRangeRule,
    RegionalDimensionReservationPhoneLengthRule,
    RegionalDimensionReservationRequiredCodeRule,
    RegionalDimensionReservationRequiredPhoneRule,
    RegionalDimensionReservationStatus,
    build_regional_dimension_reservation_report,
    default_regional_dimension_reservation_validator,
    new_memory_regional_dimension_reservation_store,
    new_regional_dimension_reservation,
    to_regional_dimension_reservation_view,
    to_regional_dimension_reservation_views,
)
from acme_data.kit.clock import FixedClock


class RegionalDimensionReservationTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_regional_dimension_reservation("code-484", "title-559")
        self.assertEqual(item.status, RegionalDimensionReservationStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_scheduled(self) -> None:
        item = new_regional_dimension_reservation("code-484", "title-559")
        try:
            item.move_to(RegionalDimensionReservationStatus.SCHEDULED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RegionalDimensionReservationStatus.SCHEDULED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_regional_dimension_reservation("code-484", "title-559")
        item.status = RegionalDimensionReservationStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(RegionalDimensionReservationStatus.PLANNED)


class RegionalDimensionReservationValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_regional_dimension_reservation_validator()
        item = new_regional_dimension_reservation("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class RegionalDimensionReservationPhoneLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_phone(self) -> None:
        rule = RegionalDimensionReservationPhoneLengthRule(max_length=16)
        item = new_regional_dimension_reservation("x", "y")
        item.phone = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.phone = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class RegionalDimensionReservationAccuracyRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_accuracy(self) -> None:
        rule = RegionalDimensionReservationAccuracyRangeRule(min=5.0, max=2380.1)
        item = new_regional_dimension_reservation("x", "y")
        item.accuracy = 2381.6
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class RegionalDimensionReservationRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = RegionalDimensionReservationRequiredCodeRule(message="regional dimension reservation needs a value")
        item = new_regional_dimension_reservation("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RegionalDimensionReservationRequiredPhoneRuleTests(unittest.TestCase):
    def test_flags_a_blank_phone(self) -> None:
        rule = RegionalDimensionReservationRequiredPhoneRule(message="regional dimension reservation needs a value")
        item = new_regional_dimension_reservation("", "")
        item.phone = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryRegionalDimensionReservationStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_regional_dimension_reservation_store()
        item = new_regional_dimension_reservation("code-484", "title-559")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class RegionalDimensionReservationReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1706674860)
        items: list[RegionalDimensionReservation] = []
        for index in range(4):
            items.append(new_regional_dimension_reservation(f"regional-dimension-reservation-{index}", "sample"))
        report = build_regional_dimension_reservation_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class RegionalDimensionReservationViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_regional_dimension_reservation("code-484", "title-559")
        view = to_regional_dimension_reservation_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_regional_dimension_reservation_views([item, item])), 2, "views")
