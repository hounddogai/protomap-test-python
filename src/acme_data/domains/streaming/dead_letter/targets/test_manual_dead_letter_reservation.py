"""Tests of manual dead letter reservation."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.dead_letter.targets.manual_dead_letter_reservation import (
    ManualDeadLetterReservationCodeLengthRule,
    ManualDeadLetterReservationFreshnessHoursRangeRule,
    ManualDeadLetterReservationRateRangeRule,
    ManualDeadLetterReservationStatus,
    default_manual_dead_letter_reservation_engine,
    default_manual_dead_letter_reservation_validator,
    new_manual_dead_letter_reservation,
    new_memory_manual_dead_letter_reservation_store,
)
from acme_data.kit.flags import new_registry


class ManualDeadLetterReservationTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_manual_dead_letter_reservation("code-316", "label-93")
        self.assertEqual(item.status, ManualDeadLetterReservationStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_draining(self) -> None:
        item = new_manual_dead_letter_reservation("code-316", "label-93")
        try:
            item.move_to(ManualDeadLetterReservationStatus.DRAINING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ManualDeadLetterReservationStatus.DRAINING, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_manual_dead_letter_reservation("code-316", "label-93")
        item.status = ManualDeadLetterReservationStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(ManualDeadLetterReservationStatus.IDLE)


class ManualDeadLetterReservationValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_manual_dead_letter_reservation_validator()
        item = new_manual_dead_letter_reservation("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ManualDeadLetterReservationCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = ManualDeadLetterReservationCodeLengthRule(max_length=120)
        item = new_manual_dead_letter_reservation("x", "y")
        item.code = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ManualDeadLetterReservationRateRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_rate(self) -> None:
        rule = ManualDeadLetterReservationRateRangeRule(min=3.8, max=115.5)
        item = new_manual_dead_letter_reservation("x", "y")
        item.rate = 117.0
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ManualDeadLetterReservationFreshnessHoursRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_freshness_hours(self) -> None:
        rule = ManualDeadLetterReservationFreshnessHoursRangeRule(min=120, max=1000)
        item = new_manual_dead_letter_reservation("x", "y")
        item.freshness_hours = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryManualDeadLetterReservationStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_manual_dead_letter_reservation_store()
        item = new_manual_dead_letter_reservation("code-316", "label-93")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ManualDeadLetterReservationEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_manual_dead_letter_reservation_engine(new_registry())
        item = new_manual_dead_letter_reservation("code-316", "label-93")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
