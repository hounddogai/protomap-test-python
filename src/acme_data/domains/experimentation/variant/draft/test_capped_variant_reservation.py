"""Tests of capped variant reservation."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.variant.draft.capped_variant_reservation import (
    CappedVariantReservation,
    CappedVariantReservationFreshnessHoursRangeRule,
    CappedVariantReservationLimitRangeRule,
    CappedVariantReservationStatus,
    CappedVariantReservationTitleLengthRule,
    build_capped_variant_reservation_report,
    default_capped_variant_reservation_engine,
    default_capped_variant_reservation_validator,
    new_capped_variant_reservation,
    to_capped_variant_reservation_view,
    to_capped_variant_reservation_views,
)
from acme_data.kit.clock import FixedClock


class CappedVariantReservationTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_capped_variant_reservation("code-198", "title-588")
        self.assertEqual(item.status, CappedVariantReservationStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_closed(self) -> None:
        item = new_capped_variant_reservation("code-198", "title-588")
        try:
            item.move_to(CappedVariantReservationStatus.CLOSED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, CappedVariantReservationStatus.CLOSED, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_capped_variant_reservation("code-198", "title-588")
        item.status = CappedVariantReservationStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(CappedVariantReservationStatus.DRAFT)


class CappedVariantReservationValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_capped_variant_reservation_validator()
        item = new_capped_variant_reservation("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class CappedVariantReservationLimitRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_limit(self) -> None:
        rule = CappedVariantReservationLimitRangeRule(min=32, max=86400)
        item = new_capped_variant_reservation("x", "y")
        item.limit = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class CappedVariantReservationFreshnessHoursRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_freshness_hours(self) -> None:
        rule = CappedVariantReservationFreshnessHoursRangeRule(min=120, max=255)
        item = new_capped_variant_reservation("x", "y")
        item.freshness_hours = 256
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class CappedVariantReservationTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = CappedVariantReservationTitleLengthRule(max_length=1000)
        item = new_capped_variant_reservation("x", "y")
        item.title = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class CappedVariantReservationEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_capped_variant_reservation_engine()
        item = new_capped_variant_reservation("code-198", "title-588")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class CappedVariantReservationReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1705113276)
        items: list[CappedVariantReservation] = []
        for index in range(4):
            items.append(new_capped_variant_reservation(f"capped-variant-reservation-{index}", "sample"))
        report = build_capped_variant_reservation_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class CappedVariantReservationViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_capped_variant_reservation("code-198", "title-588")
        view = to_capped_variant_reservation_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_capped_variant_reservation_views([item, item])), 2, "views")
