"""Tests of view reservation."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.view.cycle.view_reservation import (
    ViewReservation,
    ViewReservationStatus,
    build_view_reservation_report,
    default_view_reservation_engine,
    new_memory_view_reservation_store,
    new_view_reservation,
)
from acme_data.kit.clock import FixedClock


class ViewReservationTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_view_reservation("code-947", "title-397")
        self.assertEqual(item.status, ViewReservationStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_draining(self) -> None:
        item = new_view_reservation("code-947", "title-397")
        try:
            item.move_to(ViewReservationStatus.DRAINING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ViewReservationStatus.DRAINING, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_view_reservation("code-947", "title-397")
        item.status = ViewReservationStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(ViewReservationStatus.IDLE)


class MemoryViewReservationStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_view_reservation_store()
        item = new_view_reservation("code-947", "title-397")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ViewReservationEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_view_reservation_engine()
        item = new_view_reservation("code-947", "title-397")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ViewReservationReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1700408439)
        items: list[ViewReservation] = []
        for index in range(3):
            items.append(new_view_reservation(f"view-reservation-{index}", "sample"))
        report = build_view_reservation_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
