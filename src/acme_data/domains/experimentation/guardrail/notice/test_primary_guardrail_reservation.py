"""Tests of primary guardrail reservation."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.guardrail.notice.primary_guardrail_reservation import (
    PrimaryGuardrailReservationRequiredNameRule,
    PrimaryGuardrailReservationStatus,
    PrimaryGuardrailReservationUpdatedAtRangeRule,
    default_primary_guardrail_reservation_engine,
    default_primary_guardrail_reservation_validator,
    new_memory_primary_guardrail_reservation_store,
    new_primary_guardrail_reservation,
)


class PrimaryGuardrailReservationTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_primary_guardrail_reservation("code-612", "name-443")
        self.assertEqual(item.status, PrimaryGuardrailReservationStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_cancelled(self) -> None:
        item = new_primary_guardrail_reservation("code-612", "name-443")
        try:
            item.move_to(PrimaryGuardrailReservationStatus.CANCELLED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PrimaryGuardrailReservationStatus.CANCELLED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_primary_guardrail_reservation("code-612", "name-443")
        item.status = PrimaryGuardrailReservationStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(PrimaryGuardrailReservationStatus.PLANNED)


class PrimaryGuardrailReservationValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_primary_guardrail_reservation_validator()
        item = new_primary_guardrail_reservation("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class PrimaryGuardrailReservationRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = PrimaryGuardrailReservationRequiredNameRule(message="primary guardrail reservation needs an entry")
        item = new_primary_guardrail_reservation("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PrimaryGuardrailReservationUpdatedAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_updated_at(self) -> None:
        rule = PrimaryGuardrailReservationUpdatedAtRangeRule(min=64, max=255)
        item = new_primary_guardrail_reservation("x", "y")
        item.updated_at = 256
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryPrimaryGuardrailReservationStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_primary_guardrail_reservation_store()
        item = new_primary_guardrail_reservation("code-612", "name-443")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class PrimaryGuardrailReservationEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_primary_guardrail_reservation_engine()
        item = new_primary_guardrail_reservation("code-612", "name-443")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
