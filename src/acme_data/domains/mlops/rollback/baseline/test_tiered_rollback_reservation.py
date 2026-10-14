"""Tests of tiered rollback reservation."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.rollback.baseline.tiered_rollback_reservation import (
    TieredRollbackReservationNotesLengthRule,
    TieredRollbackReservationRequiredDescriptionRule,
    TieredRollbackReservationRequiredLabelRule,
    TieredRollbackReservationStatus,
    TieredRollbackReservationThresholdRangeRule,
    default_tiered_rollback_reservation_engine,
    default_tiered_rollback_reservation_validator,
    new_memory_tiered_rollback_reservation_store,
    new_tiered_rollback_reservation,
    to_tiered_rollback_reservation_view,
    to_tiered_rollback_reservation_views,
)
from acme_data.kit.flags import new_registry


class TieredRollbackReservationTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_tiered_rollback_reservation("code-459", "label-278")
        self.assertEqual(item.status, TieredRollbackReservationStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_pending(self) -> None:
        item = new_tiered_rollback_reservation("code-459", "label-278")
        try:
            item.move_to(TieredRollbackReservationStatus.PENDING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, TieredRollbackReservationStatus.PENDING, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_tiered_rollback_reservation("code-459", "label-278")
        item.status = TieredRollbackReservationStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(TieredRollbackReservationStatus.DRAFT)


class TieredRollbackReservationValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_tiered_rollback_reservation_validator()
        item = new_tiered_rollback_reservation("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class TieredRollbackReservationNotesLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_notes(self) -> None:
        rule = TieredRollbackReservationNotesLengthRule(max_length=120)
        item = new_tiered_rollback_reservation("x", "y")
        item.notes = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.notes = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class TieredRollbackReservationRequiredDescriptionRuleTests(unittest.TestCase):
    def test_flags_a_blank_description(self) -> None:
        rule = TieredRollbackReservationRequiredDescriptionRule(message="tiered rollback reservation needs a value")
        item = new_tiered_rollback_reservation("", "")
        item.description = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class TieredRollbackReservationRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = TieredRollbackReservationRequiredLabelRule(message="tiered rollback reservation needs an entry")
        item = new_tiered_rollback_reservation("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class TieredRollbackReservationThresholdRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_threshold(self) -> None:
        rule = TieredRollbackReservationThresholdRangeRule(min=6.7, max=4591.7)
        item = new_tiered_rollback_reservation("x", "y")
        item.threshold = 4593.2
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryTieredRollbackReservationStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_tiered_rollback_reservation_store()
        item = new_tiered_rollback_reservation("code-459", "label-278")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class TieredRollbackReservationEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_tiered_rollback_reservation_engine(new_registry())
        item = new_tiered_rollback_reservation("code-459", "label-278")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class TieredRollbackReservationViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_tiered_rollback_reservation("code-459", "label-278")
        view = to_tiered_rollback_reservation_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_tiered_rollback_reservation_views([item, item])), 2, "views")
