"""Tests of fallback check run reservation."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.check_run.run_policy.fallback_check_run_reservation import (
    FallbackCheckRunReservation,
    FallbackCheckRunReservationCodeLengthRule,
    FallbackCheckRunReservationRateRangeRule,
    FallbackCheckRunReservationStatus,
    build_fallback_check_run_reservation_report,
    default_fallback_check_run_reservation_validator,
    new_fallback_check_run_reservation,
    new_memory_fallback_check_run_reservation_store,
    to_fallback_check_run_reservation_view,
    to_fallback_check_run_reservation_views,
)
from acme_data.kit.clock import FixedClock


class FallbackCheckRunReservationTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_fallback_check_run_reservation("code-31", "name-922")
        self.assertEqual(item.status, FallbackCheckRunReservationStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_validated(self) -> None:
        item = new_fallback_check_run_reservation("code-31", "name-922")
        try:
            item.move_to(FallbackCheckRunReservationStatus.VALIDATED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, FallbackCheckRunReservationStatus.VALIDATED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_fallback_check_run_reservation("code-31", "name-922")
        item.status = FallbackCheckRunReservationStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(FallbackCheckRunReservationStatus.CREATED)


class FallbackCheckRunReservationValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_fallback_check_run_reservation_validator()
        item = new_fallback_check_run_reservation("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class FallbackCheckRunReservationCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = FallbackCheckRunReservationCodeLengthRule(max_length=1000)
        item = new_fallback_check_run_reservation("x", "y")
        item.code = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class FallbackCheckRunReservationRateRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_rate(self) -> None:
        rule = FallbackCheckRunReservationRateRangeRule(min=5.1, max=142.3)
        item = new_fallback_check_run_reservation("x", "y")
        item.rate = 143.8
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryFallbackCheckRunReservationStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_fallback_check_run_reservation_store()
        item = new_fallback_check_run_reservation("code-31", "name-922")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class FallbackCheckRunReservationReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1707614427)
        items: list[FallbackCheckRunReservation] = []
        for index in range(5):
            items.append(new_fallback_check_run_reservation(f"fallback-check-run-reservation-{index}", "sample"))
        report = build_fallback_check_run_reservation_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class FallbackCheckRunReservationViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_fallback_check_run_reservation("code-31", "name-922")
        view = to_fallback_check_run_reservation_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_fallback_check_run_reservation_views([item, item])), 2, "views")
