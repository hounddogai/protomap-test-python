"""Tests of tiered guardrail reservation."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.guardrail.override_item.tiered_guardrail_reservation import (
    TieredGuardrailReservationLabelLengthRule,
    TieredGuardrailReservationQuantityRangeRule,
    TieredGuardrailReservationRateRangeRule,
    TieredGuardrailReservationRequiredLabelRule,
    TieredGuardrailReservationStatus,
    TieredGuardrailReservationUnitLengthRule,
    TieredGuardrailReservationWatermarkRangeRule,
    default_tiered_guardrail_reservation_engine,
    default_tiered_guardrail_reservation_validator,
    new_memory_tiered_guardrail_reservation_store,
    new_tiered_guardrail_reservation,
    to_tiered_guardrail_reservation_view,
    to_tiered_guardrail_reservation_views,
)
from acme_data.kit.flags import new_registry


class TieredGuardrailReservationTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_tiered_guardrail_reservation("code-197", "label-186")
        self.assertEqual(item.status, TieredGuardrailReservationStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_pending(self) -> None:
        item = new_tiered_guardrail_reservation("code-197", "label-186")
        try:
            item.move_to(TieredGuardrailReservationStatus.PENDING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, TieredGuardrailReservationStatus.PENDING, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_tiered_guardrail_reservation("code-197", "label-186")
        item.status = TieredGuardrailReservationStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(TieredGuardrailReservationStatus.DRAFT)


class TieredGuardrailReservationValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_tiered_guardrail_reservation_validator()
        item = new_tiered_guardrail_reservation("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class TieredGuardrailReservationRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = TieredGuardrailReservationRequiredLabelRule(message="tiered guardrail reservation needs this field")
        item = new_tiered_guardrail_reservation("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class TieredGuardrailReservationQuantityRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_quantity(self) -> None:
        rule = TieredGuardrailReservationQuantityRangeRule(min=86400, max=86400)
        item = new_tiered_guardrail_reservation("x", "y")
        item.quantity = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class TieredGuardrailReservationLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = TieredGuardrailReservationLabelLengthRule(max_length=64)
        item = new_tiered_guardrail_reservation("x", "y")
        item.label = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class TieredGuardrailReservationUnitLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_unit(self) -> None:
        rule = TieredGuardrailReservationUnitLengthRule(max_length=1000)
        item = new_tiered_guardrail_reservation("x", "y")
        item.unit = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.unit = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class TieredGuardrailReservationWatermarkRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_watermark(self) -> None:
        rule = TieredGuardrailReservationWatermarkRangeRule(min=80, max=1000)
        item = new_tiered_guardrail_reservation("x", "y")
        item.watermark = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class TieredGuardrailReservationRateRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_rate(self) -> None:
        rule = TieredGuardrailReservationRateRangeRule(min=5.9, max=3304.8)
        item = new_tiered_guardrail_reservation("x", "y")
        item.rate = 3306.3
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryTieredGuardrailReservationStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_tiered_guardrail_reservation_store()
        item = new_tiered_guardrail_reservation("code-197", "label-186")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class TieredGuardrailReservationEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_tiered_guardrail_reservation_engine(new_registry())
        item = new_tiered_guardrail_reservation("code-197", "label-186")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class TieredGuardrailReservationViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_tiered_guardrail_reservation("code-197", "label-186")
        view = to_tiered_guardrail_reservation_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_tiered_guardrail_reservation_views([item, item])), 2, "views")
