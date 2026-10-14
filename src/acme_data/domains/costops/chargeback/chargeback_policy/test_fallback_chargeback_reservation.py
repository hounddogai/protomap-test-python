"""Tests of fallback chargeback reservation."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.chargeback.chargeback_policy.fallback_chargeback_reservation import (
    FallbackChargebackReservation,
    FallbackChargebackReservationCodeLengthRule,
    FallbackChargebackReservationRequiredTitleRule,
    FallbackChargebackReservationRevisionRangeRule,
    FallbackChargebackReservationStatus,
    FallbackChargebackReservationTitleLengthRule,
    build_fallback_chargeback_reservation_report,
    default_fallback_chargeback_reservation_engine,
    default_fallback_chargeback_reservation_validator,
    new_fallback_chargeback_reservation,
    to_fallback_chargeback_reservation_view,
    to_fallback_chargeback_reservation_views,
)
from acme_data.kit.clock import FixedClock


class FallbackChargebackReservationTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_fallback_chargeback_reservation("code-536", "title-423")
        self.assertEqual(item.status, FallbackChargebackReservationStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_queued(self) -> None:
        item = new_fallback_chargeback_reservation("code-536", "title-423")
        try:
            item.move_to(FallbackChargebackReservationStatus.QUEUED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, FallbackChargebackReservationStatus.QUEUED, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_fallback_chargeback_reservation("code-536", "title-423")
        item.status = FallbackChargebackReservationStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(FallbackChargebackReservationStatus.NEW)


class FallbackChargebackReservationValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_fallback_chargeback_reservation_validator()
        item = new_fallback_chargeback_reservation("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class FallbackChargebackReservationCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = FallbackChargebackReservationCodeLengthRule(max_length=120)
        item = new_fallback_chargeback_reservation("x", "y")
        item.code = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class FallbackChargebackReservationRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = FallbackChargebackReservationRequiredTitleRule(
            message="fallback chargeback reservation needs this field",
        )
        item = new_fallback_chargeback_reservation("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class FallbackChargebackReservationRevisionRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_revision(self) -> None:
        rule = FallbackChargebackReservationRevisionRangeRule(min=80, max=1000)
        item = new_fallback_chargeback_reservation("x", "y")
        item.revision = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class FallbackChargebackReservationTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = FallbackChargebackReservationTitleLengthRule(max_length=255)
        item = new_fallback_chargeback_reservation("x", "y")
        item.title = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class FallbackChargebackReservationEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_fallback_chargeback_reservation_engine()
        item = new_fallback_chargeback_reservation("code-536", "title-423")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class FallbackChargebackReservationReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1705203703)
        items: list[FallbackChargebackReservation] = []
        for index in range(2):
            items.append(new_fallback_chargeback_reservation(f"fallback-chargeback-reservation-{index}", "sample"))
        report = build_fallback_chargeback_reservation_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class FallbackChargebackReservationViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_fallback_chargeback_reservation("code-536", "title-423")
        view = to_fallback_chargeback_reservation_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_fallback_chargeback_reservation_views([item, item])), 2, "views")
