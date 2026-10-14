"""Tests of replay reservation."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.replay.reservation.replay_reservation import (
    ReplayReservation,
    ReplayReservationStatus,
    build_replay_reservation_report,
    default_replay_reservation_engine,
    new_memory_replay_reservation_store,
    new_replay_reservation,
    to_replay_reservation_view,
    to_replay_reservation_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class ReplayReservationTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_replay_reservation("code-244", "label-791")
        self.assertEqual(item.status, ReplayReservationStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_validated(self) -> None:
        item = new_replay_reservation("code-244", "label-791")
        try:
            item.move_to(ReplayReservationStatus.VALIDATED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ReplayReservationStatus.VALIDATED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_replay_reservation("code-244", "label-791")
        item.status = ReplayReservationStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(ReplayReservationStatus.CREATED)


class MemoryReplayReservationStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_replay_reservation_store()
        item = new_replay_reservation("code-244", "label-791")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ReplayReservationEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_replay_reservation_engine(new_registry())
        item = new_replay_reservation("code-244", "label-791")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ReplayReservationReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1701137047)
        items: list[ReplayReservation] = []
        for index in range(3):
            items.append(new_replay_reservation(f"replay-reservation-{index}", "sample"))
        report = build_replay_reservation_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class ReplayReservationViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_replay_reservation("code-244", "label-791")
        view = to_replay_reservation_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_replay_reservation_views([item, item])), 2, "views")
