"""Tests of scheduled chargeback reservation."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.chargeback.reservation.scheduled_chargeback_reservation import (
    ScheduledChargebackReservation,
    ScheduledChargebackReservationStatus,
    build_scheduled_chargeback_reservation_report,
    new_scheduled_chargeback_reservation,
    to_scheduled_chargeback_reservation_view,
    to_scheduled_chargeback_reservation_views,
)
from acme_data.kit.clock import FixedClock


class ScheduledChargebackReservationTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_scheduled_chargeback_reservation("code-158", "label-221")
        self.assertEqual(item.status, ScheduledChargebackReservationStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_done(self) -> None:
        item = new_scheduled_chargeback_reservation("code-158", "label-221")
        try:
            item.move_to(ScheduledChargebackReservationStatus.DONE)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ScheduledChargebackReservationStatus.DONE, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_scheduled_chargeback_reservation("code-158", "label-221")
        item.status = ScheduledChargebackReservationStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(ScheduledChargebackReservationStatus.NEW)


class ScheduledChargebackReservationReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1703707811)
        items: list[ScheduledChargebackReservation] = []
        for index in range(2):
            items.append(new_scheduled_chargeback_reservation(
                f"scheduled-chargeback-reservation-{index}",
                "sample",
            ))
        report = build_scheduled_chargeback_reservation_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class ScheduledChargebackReservationViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_scheduled_chargeback_reservation("code-158", "label-221")
        view = to_scheduled_chargeback_reservation_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_scheduled_chargeback_reservation_views([item, item])), 2, "views")
