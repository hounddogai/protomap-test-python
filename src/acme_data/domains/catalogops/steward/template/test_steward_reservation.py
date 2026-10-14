"""Tests of steward reservation."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.steward.template.steward_reservation import (
    StewardReservationStatus,
    default_steward_reservation_engine,
    new_memory_steward_reservation_store,
    new_steward_reservation,
)


class StewardReservationTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_steward_reservation("code-526", "title-751")
        self.assertEqual(item.status, StewardReservationStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_draining(self) -> None:
        item = new_steward_reservation("code-526", "title-751")
        try:
            item.move_to(StewardReservationStatus.DRAINING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, StewardReservationStatus.DRAINING, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_steward_reservation("code-526", "title-751")
        item.status = StewardReservationStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(StewardReservationStatus.IDLE)


class MemoryStewardReservationStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_steward_reservation_store()
        item = new_steward_reservation("code-526", "title-751")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class StewardReservationEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_steward_reservation_engine()
        item = new_steward_reservation("code-526", "title-751")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
