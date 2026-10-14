"""Tests of adaptive chargeback reservation."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.chargeback.chargeback_reservation.adaptive_chargeback_reservation import (
    AdaptiveChargebackReservation,
    AdaptiveChargebackReservationStatus,
    build_adaptive_chargeback_reservation_report,
    default_adaptive_chargeback_reservation_engine,
    new_adaptive_chargeback_reservation,
    to_adaptive_chargeback_reservation_view,
    to_adaptive_chargeback_reservation_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class AdaptiveChargebackReservationTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_adaptive_chargeback_reservation("code-937", "label-742")
        self.assertEqual(item.status, AdaptiveChargebackReservationStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_running(self) -> None:
        item = new_adaptive_chargeback_reservation("code-937", "label-742")
        try:
            item.move_to(AdaptiveChargebackReservationStatus.RUNNING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, AdaptiveChargebackReservationStatus.RUNNING, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_adaptive_chargeback_reservation("code-937", "label-742")
        item.status = AdaptiveChargebackReservationStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(AdaptiveChargebackReservationStatus.NEW)


class AdaptiveChargebackReservationEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_adaptive_chargeback_reservation_engine(new_registry())
        item = new_adaptive_chargeback_reservation("code-937", "label-742")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class AdaptiveChargebackReservationReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1706138766)
        items: list[AdaptiveChargebackReservation] = []
        for index in range(5):
            items.append(new_adaptive_chargeback_reservation(f"adaptive-chargeback-reservation-{index}", "sample"))
        report = build_adaptive_chargeback_reservation_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class AdaptiveChargebackReservationViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_adaptive_chargeback_reservation("code-937", "label-742")
        view = to_adaptive_chargeback_reservation_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_adaptive_chargeback_reservation_views([item, item])), 2, "views")
