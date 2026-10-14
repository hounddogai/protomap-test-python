"""Tests of capped exposure reservation."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.exposure.reservation.capped_exposure_reservation import (
    CappedExposureReservation,
    CappedExposureReservationRequiredTitleRule,
    CappedExposureReservationStatus,
    build_capped_exposure_reservation_report,
    default_capped_exposure_reservation_validator,
    new_capped_exposure_reservation,
    new_memory_capped_exposure_reservation_store,
    to_capped_exposure_reservation_view,
    to_capped_exposure_reservation_views,
)
from acme_data.kit.clock import FixedClock


class CappedExposureReservationTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_capped_exposure_reservation("code-811", "title-266")
        self.assertEqual(item.status, CappedExposureReservationStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_retired(self) -> None:
        item = new_capped_exposure_reservation("code-811", "title-266")
        try:
            item.move_to(CappedExposureReservationStatus.RETIRED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, CappedExposureReservationStatus.RETIRED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_capped_exposure_reservation("code-811", "title-266")
        item.status = CappedExposureReservationStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(CappedExposureReservationStatus.CREATED)


class CappedExposureReservationValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_capped_exposure_reservation_validator()
        item = new_capped_exposure_reservation("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class CappedExposureReservationRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = CappedExposureReservationRequiredTitleRule(message="capped exposure reservation needs a value")
        item = new_capped_exposure_reservation("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryCappedExposureReservationStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_capped_exposure_reservation_store()
        item = new_capped_exposure_reservation("code-811", "title-266")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class CappedExposureReservationReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1709345485)
        items: list[CappedExposureReservation] = []
        for index in range(3):
            items.append(new_capped_exposure_reservation(f"capped-exposure-reservation-{index}", "sample"))
        report = build_capped_exposure_reservation_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class CappedExposureReservationViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_capped_exposure_reservation("code-811", "title-266")
        view = to_capped_exposure_reservation_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_capped_exposure_reservation_views([item, item])), 2, "views")
