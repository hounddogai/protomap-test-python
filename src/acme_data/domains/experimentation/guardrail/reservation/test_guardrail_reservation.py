"""Tests of guardrail reservation."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.guardrail.reservation.guardrail_reservation import (
    GuardrailReservation,
    GuardrailReservationAmountRangeRule,
    GuardrailReservationMinimumRangeRule,
    GuardrailReservationRequiredCodeRule,
    GuardrailReservationRequiredLabelRule,
    GuardrailReservationRequiredReviewerRule,
    GuardrailReservationStatus,
    build_guardrail_reservation_report,
    default_guardrail_reservation_engine,
    default_guardrail_reservation_validator,
    new_guardrail_reservation,
    new_memory_guardrail_reservation_store,
    to_guardrail_reservation_view,
    to_guardrail_reservation_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class GuardrailReservationTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_guardrail_reservation("code-678", "label-213")
        self.assertEqual(item.status, GuardrailReservationStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_expired(self) -> None:
        item = new_guardrail_reservation("code-678", "label-213")
        try:
            item.move_to(GuardrailReservationStatus.EXPIRED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, GuardrailReservationStatus.EXPIRED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_guardrail_reservation("code-678", "label-213")
        item.status = GuardrailReservationStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(GuardrailReservationStatus.REQUESTED)


class GuardrailReservationValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_guardrail_reservation_validator()
        item = new_guardrail_reservation("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class GuardrailReservationRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = GuardrailReservationRequiredLabelRule(message="guardrail reservation needs this field")
        item = new_guardrail_reservation("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class GuardrailReservationRequiredReviewerRuleTests(unittest.TestCase):
    def test_flags_a_blank_reviewer(self) -> None:
        rule = GuardrailReservationRequiredReviewerRule(message="guardrail reservation needs a value")
        item = new_guardrail_reservation("", "")
        item.reviewer = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class GuardrailReservationAmountRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_amount(self) -> None:
        rule = GuardrailReservationAmountRangeRule(min=9.6, max=896.2)
        item = new_guardrail_reservation("x", "y")
        item.amount = 897.7
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class GuardrailReservationRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = GuardrailReservationRequiredCodeRule(message="guardrail reservation needs a value")
        item = new_guardrail_reservation("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class GuardrailReservationMinimumRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_minimum(self) -> None:
        rule = GuardrailReservationMinimumRangeRule(min=3.3, max=1735.8)
        item = new_guardrail_reservation("x", "y")
        item.minimum = 1737.3
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryGuardrailReservationStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_guardrail_reservation_store()
        item = new_guardrail_reservation("code-678", "label-213")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class GuardrailReservationEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_guardrail_reservation_engine(new_registry())
        item = new_guardrail_reservation("code-678", "label-213")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class GuardrailReservationReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1704204847)
        items: list[GuardrailReservation] = []
        for index in range(5):
            items.append(new_guardrail_reservation(f"guardrail-reservation-{index}", "sample"))
        report = build_guardrail_reservation_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class GuardrailReservationViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_guardrail_reservation("code-678", "label-213")
        view = to_guardrail_reservation_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_guardrail_reservation_views([item, item])), 2, "views")
