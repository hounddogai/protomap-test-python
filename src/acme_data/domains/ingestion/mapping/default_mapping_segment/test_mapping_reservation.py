"""Tests of mapping reservation."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.mapping.default_mapping_segment.mapping_reservation import (
    MappingReservationStatus,
    default_mapping_reservation_engine,
    new_mapping_reservation,
    new_memory_mapping_reservation_store,
)


class MappingReservationTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_mapping_reservation("code-775", "title-429")
        self.assertEqual(item.status, MappingReservationStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_expired(self) -> None:
        item = new_mapping_reservation("code-775", "title-429")
        try:
            item.move_to(MappingReservationStatus.EXPIRED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, MappingReservationStatus.EXPIRED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_mapping_reservation("code-775", "title-429")
        item.status = MappingReservationStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(MappingReservationStatus.REQUESTED)


class MemoryMappingReservationStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_mapping_reservation_store()
        item = new_mapping_reservation("code-775", "title-429")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class MappingReservationEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_mapping_reservation_engine()
        item = new_mapping_reservation("code-775", "title-429")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
