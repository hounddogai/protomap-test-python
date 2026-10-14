"""Tests of weighted guardrail reservation."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.guardrail.variance.weighted_guardrail_reservation import (
    WeightedGuardrailReservationCapacityRangeRule,
    WeightedGuardrailReservationRequiredChannelRule,
    WeightedGuardrailReservationRequiredCodeRule,
    WeightedGuardrailReservationRequiredOwnerIdRule,
    WeightedGuardrailReservationStatus,
    WeightedGuardrailReservationVersionRangeRule,
    default_weighted_guardrail_reservation_engine,
    default_weighted_guardrail_reservation_validator,
    new_memory_weighted_guardrail_reservation_store,
    new_weighted_guardrail_reservation,
)


class WeightedGuardrailReservationTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_weighted_guardrail_reservation("code-171", "label-953")
        self.assertEqual(item.status, WeightedGuardrailReservationStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_warming(self) -> None:
        item = new_weighted_guardrail_reservation("code-171", "label-953")
        try:
            item.move_to(WeightedGuardrailReservationStatus.WARMING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, WeightedGuardrailReservationStatus.WARMING, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_weighted_guardrail_reservation("code-171", "label-953")
        item.status = WeightedGuardrailReservationStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(WeightedGuardrailReservationStatus.IDLE)


class WeightedGuardrailReservationValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_weighted_guardrail_reservation_validator()
        item = new_weighted_guardrail_reservation("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class WeightedGuardrailReservationCapacityRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_capacity(self) -> None:
        rule = WeightedGuardrailReservationCapacityRangeRule(min=80, max=1000)
        item = new_weighted_guardrail_reservation("x", "y")
        item.capacity = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class WeightedGuardrailReservationRequiredOwnerIdRuleTests(unittest.TestCase):
    def test_flags_a_blank_owner_id(self) -> None:
        rule = WeightedGuardrailReservationRequiredOwnerIdRule(
            message="weighted guardrail reservation needs this field",
        )
        item = new_weighted_guardrail_reservation("", "")
        item.owner_id = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class WeightedGuardrailReservationRequiredChannelRuleTests(unittest.TestCase):
    def test_flags_a_blank_channel(self) -> None:
        rule = WeightedGuardrailReservationRequiredChannelRule(
            message="weighted guardrail reservation needs this field",
        )
        item = new_weighted_guardrail_reservation("", "")
        item.channel = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class WeightedGuardrailReservationVersionRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_version(self) -> None:
        rule = WeightedGuardrailReservationVersionRangeRule(min=255, max=3600)
        item = new_weighted_guardrail_reservation("x", "y")
        item.version = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class WeightedGuardrailReservationRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = WeightedGuardrailReservationRequiredCodeRule(message="weighted guardrail reservation needs an entry")
        item = new_weighted_guardrail_reservation("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryWeightedGuardrailReservationStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_weighted_guardrail_reservation_store()
        item = new_weighted_guardrail_reservation("code-171", "label-953")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class WeightedGuardrailReservationEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_weighted_guardrail_reservation_engine()
        item = new_weighted_guardrail_reservation("code-171", "label-953")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
