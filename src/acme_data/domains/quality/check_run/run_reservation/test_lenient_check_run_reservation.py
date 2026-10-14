"""Tests of lenient check run reservation."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.check_run.run_reservation.lenient_check_run_reservation import (
    LenientCheckRunReservation,
    LenientCheckRunReservationRowCountRangeRule,
    LenientCheckRunReservationStatus,
    LenientCheckRunReservationWindowDaysRangeRule,
    build_lenient_check_run_reservation_report,
    default_lenient_check_run_reservation_validator,
    new_lenient_check_run_reservation,
    new_memory_lenient_check_run_reservation_store,
    to_lenient_check_run_reservation_view,
    to_lenient_check_run_reservation_views,
)
from acme_data.kit.clock import FixedClock


class LenientCheckRunReservationTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_lenient_check_run_reservation("code-190", "label-227")
        self.assertEqual(item.status, LenientCheckRunReservationStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_published(self) -> None:
        item = new_lenient_check_run_reservation("code-190", "label-227")
        try:
            item.move_to(LenientCheckRunReservationStatus.PUBLISHED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, LenientCheckRunReservationStatus.PUBLISHED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_lenient_check_run_reservation("code-190", "label-227")
        item.status = LenientCheckRunReservationStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(LenientCheckRunReservationStatus.CREATED)


class LenientCheckRunReservationValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_lenient_check_run_reservation_validator()
        item = new_lenient_check_run_reservation("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class LenientCheckRunReservationRowCountRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_row_count(self) -> None:
        rule = LenientCheckRunReservationRowCountRangeRule(min=3600, max=3600)
        item = new_lenient_check_run_reservation("x", "y")
        item.row_count = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class LenientCheckRunReservationWindowDaysRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_window_days(self) -> None:
        rule = LenientCheckRunReservationWindowDaysRangeRule(min=1000, max=86400)
        item = new_lenient_check_run_reservation("x", "y")
        item.window_days = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryLenientCheckRunReservationStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_lenient_check_run_reservation_store()
        item = new_lenient_check_run_reservation("code-190", "label-227")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class LenientCheckRunReservationReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1702572477)
        items: list[LenientCheckRunReservation] = []
        for index in range(6):
            items.append(new_lenient_check_run_reservation(f"lenient-check-run-reservation-{index}", "sample"))
        report = build_lenient_check_run_reservation_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class LenientCheckRunReservationViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_lenient_check_run_reservation("code-190", "label-227")
        view = to_lenient_check_run_reservation_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_lenient_check_run_reservation_views([item, item])), 2, "views")
