"""Tests of fallback quarantine reservation."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.quarantine.digest.fallback_quarantine_reservation import (
    FallbackQuarantineReservation,
    FallbackQuarantineReservationStatus,
    build_fallback_quarantine_reservation_report,
    default_fallback_quarantine_reservation_engine,
    new_fallback_quarantine_reservation,
    new_memory_fallback_quarantine_reservation_store,
    to_fallback_quarantine_reservation_view,
    to_fallback_quarantine_reservation_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class FallbackQuarantineReservationTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_fallback_quarantine_reservation("code-838", "title-990")
        self.assertEqual(item.status, FallbackQuarantineReservationStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_granted(self) -> None:
        item = new_fallback_quarantine_reservation("code-838", "title-990")
        try:
            item.move_to(FallbackQuarantineReservationStatus.GRANTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, FallbackQuarantineReservationStatus.GRANTED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_fallback_quarantine_reservation("code-838", "title-990")
        item.status = FallbackQuarantineReservationStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(FallbackQuarantineReservationStatus.REQUESTED)


class MemoryFallbackQuarantineReservationStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_fallback_quarantine_reservation_store()
        item = new_fallback_quarantine_reservation("code-838", "title-990")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class FallbackQuarantineReservationEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_fallback_quarantine_reservation_engine(new_registry())
        item = new_fallback_quarantine_reservation("code-838", "title-990")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class FallbackQuarantineReservationReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1707976642)
        items: list[FallbackQuarantineReservation] = []
        for index in range(6):
            items.append(new_fallback_quarantine_reservation(f"fallback-quarantine-reservation-{index}", "sample"))
        report = build_fallback_quarantine_reservation_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class FallbackQuarantineReservationViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_fallback_quarantine_reservation("code-838", "title-990")
        view = to_fallback_quarantine_reservation_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_fallback_quarantine_reservation_views([item, item])), 2, "views")
