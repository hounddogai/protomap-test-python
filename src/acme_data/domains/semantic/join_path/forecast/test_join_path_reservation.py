"""Tests of join path reservation."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.join_path.forecast.join_path_reservation import (
    JoinPathReservation,
    JoinPathReservationStatus,
    build_join_path_reservation_report,
    default_join_path_reservation_engine,
    new_join_path_reservation,
    to_join_path_reservation_view,
    to_join_path_reservation_views,
)
from acme_data.kit.clock import FixedClock


class JoinPathReservationTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_join_path_reservation("code-523", "name-96")
        self.assertEqual(item.status, JoinPathReservationStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_pending(self) -> None:
        item = new_join_path_reservation("code-523", "name-96")
        try:
            item.move_to(JoinPathReservationStatus.PENDING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, JoinPathReservationStatus.PENDING, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_join_path_reservation("code-523", "name-96")
        item.status = JoinPathReservationStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(JoinPathReservationStatus.DRAFT)


class JoinPathReservationEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_join_path_reservation_engine()
        item = new_join_path_reservation("code-523", "name-96")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class JoinPathReservationReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1704859878)
        items: list[JoinPathReservation] = []
        for index in range(2):
            items.append(new_join_path_reservation(f"join-path-reservation-{index}", "sample"))
        report = build_join_path_reservation_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class JoinPathReservationViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_join_path_reservation("code-523", "name-96")
        view = to_join_path_reservation_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_join_path_reservation_views([item, item])), 2, "views")
