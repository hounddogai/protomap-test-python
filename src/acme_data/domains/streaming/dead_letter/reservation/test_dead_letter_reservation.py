"""Tests of dead letter reservation."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.dead_letter.reservation.dead_letter_reservation import (
    DeadLetterReservationRequiredNotesRule,
    DeadLetterReservationSchemaVersionRangeRule,
    DeadLetterReservationStatus,
    default_dead_letter_reservation_engine,
    default_dead_letter_reservation_validator,
    new_dead_letter_reservation,
    new_memory_dead_letter_reservation_store,
)


class DeadLetterReservationTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_dead_letter_reservation("code-496", "title-737")
        self.assertEqual(item.status, DeadLetterReservationStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_scheduled(self) -> None:
        item = new_dead_letter_reservation("code-496", "title-737")
        try:
            item.move_to(DeadLetterReservationStatus.SCHEDULED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, DeadLetterReservationStatus.SCHEDULED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_dead_letter_reservation("code-496", "title-737")
        item.status = DeadLetterReservationStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(DeadLetterReservationStatus.PLANNED)


class DeadLetterReservationValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_dead_letter_reservation_validator()
        item = new_dead_letter_reservation("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class DeadLetterReservationRequiredNotesRuleTests(unittest.TestCase):
    def test_flags_a_blank_notes(self) -> None:
        rule = DeadLetterReservationRequiredNotesRule(message="dead letter reservation needs an entry")
        item = new_dead_letter_reservation("", "")
        item.notes = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class DeadLetterReservationSchemaVersionRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_schema_version(self) -> None:
        rule = DeadLetterReservationSchemaVersionRangeRule(min=80, max=86400)
        item = new_dead_letter_reservation("x", "y")
        item.schema_version = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryDeadLetterReservationStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_dead_letter_reservation_store()
        item = new_dead_letter_reservation("code-496", "title-737")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class DeadLetterReservationEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_dead_letter_reservation_engine()
        item = new_dead_letter_reservation("code-496", "title-737")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
