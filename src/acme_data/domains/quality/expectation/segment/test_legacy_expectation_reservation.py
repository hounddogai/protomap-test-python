"""Tests of legacy expectation reservation."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.expectation.segment.legacy_expectation_reservation import (
    LegacyExpectationReservationStatus,
    default_legacy_expectation_reservation_engine,
    new_legacy_expectation_reservation,
    new_memory_legacy_expectation_reservation_store,
    to_legacy_expectation_reservation_view,
    to_legacy_expectation_reservation_views,
)


class LegacyExpectationReservationTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_legacy_expectation_reservation("code-768", "title-160")
        self.assertEqual(item.status, LegacyExpectationReservationStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_queued(self) -> None:
        item = new_legacy_expectation_reservation("code-768", "title-160")
        try:
            item.move_to(LegacyExpectationReservationStatus.QUEUED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, LegacyExpectationReservationStatus.QUEUED, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_legacy_expectation_reservation("code-768", "title-160")
        item.status = LegacyExpectationReservationStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(LegacyExpectationReservationStatus.NEW)


class MemoryLegacyExpectationReservationStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_legacy_expectation_reservation_store()
        item = new_legacy_expectation_reservation("code-768", "title-160")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class LegacyExpectationReservationEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_legacy_expectation_reservation_engine()
        item = new_legacy_expectation_reservation("code-768", "title-160")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class LegacyExpectationReservationViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_legacy_expectation_reservation("code-768", "title-160")
        view = to_legacy_expectation_reservation_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_legacy_expectation_reservation_views([item, item])), 2, "views")
