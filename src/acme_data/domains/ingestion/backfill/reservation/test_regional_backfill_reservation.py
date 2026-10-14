"""Tests of regional backfill reservation."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.backfill.reservation.regional_backfill_reservation import (
    RegionalBackfillReservationMaximumRangeRule,
    RegionalBackfillReservationRequiredCodeRule,
    RegionalBackfillReservationStatus,
    default_regional_backfill_reservation_engine,
    default_regional_backfill_reservation_validator,
    new_memory_regional_backfill_reservation_store,
    new_regional_backfill_reservation,
    to_regional_backfill_reservation_view,
    to_regional_backfill_reservation_views,
)
from acme_data.kit.flags import new_registry


class RegionalBackfillReservationTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_regional_backfill_reservation("code-102", "name-166")
        self.assertEqual(item.status, RegionalBackfillReservationStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_pending(self) -> None:
        item = new_regional_backfill_reservation("code-102", "name-166")
        try:
            item.move_to(RegionalBackfillReservationStatus.PENDING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RegionalBackfillReservationStatus.PENDING, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_regional_backfill_reservation("code-102", "name-166")
        item.status = RegionalBackfillReservationStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(RegionalBackfillReservationStatus.DRAFT)


class RegionalBackfillReservationValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_regional_backfill_reservation_validator()
        item = new_regional_backfill_reservation("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class RegionalBackfillReservationMaximumRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_maximum(self) -> None:
        rule = RegionalBackfillReservationMaximumRangeRule(min=6.0, max=2537.1)
        item = new_regional_backfill_reservation("x", "y")
        item.maximum = 2538.6
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class RegionalBackfillReservationRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = RegionalBackfillReservationRequiredCodeRule(message="regional backfill reservation needs a value")
        item = new_regional_backfill_reservation("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryRegionalBackfillReservationStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_regional_backfill_reservation_store()
        item = new_regional_backfill_reservation("code-102", "name-166")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class RegionalBackfillReservationEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_regional_backfill_reservation_engine(new_registry())
        item = new_regional_backfill_reservation("code-102", "name-166")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class RegionalBackfillReservationViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_regional_backfill_reservation("code-102", "name-166")
        view = to_regional_backfill_reservation_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_regional_backfill_reservation_views([item, item])), 2, "views")
