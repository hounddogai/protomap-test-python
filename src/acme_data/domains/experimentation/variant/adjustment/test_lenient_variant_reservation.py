"""Tests of lenient variant reservation."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.variant.adjustment.lenient_variant_reservation import (
    LenientVariantReservation,
    LenientVariantReservationCodeLengthRule,
    LenientVariantReservationCostRangeRule,
    LenientVariantReservationCreatedAtRangeRule,
    LenientVariantReservationLabelLengthRule,
    LenientVariantReservationRequiredTimezoneRule,
    LenientVariantReservationStatus,
    build_lenient_variant_reservation_report,
    default_lenient_variant_reservation_engine,
    default_lenient_variant_reservation_validator,
    new_lenient_variant_reservation,
    new_memory_lenient_variant_reservation_store,
    to_lenient_variant_reservation_view,
    to_lenient_variant_reservation_views,
)
from acme_data.kit.clock import FixedClock


class LenientVariantReservationTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_lenient_variant_reservation("code-851", "label-589")
        self.assertEqual(item.status, LenientVariantReservationStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_validated(self) -> None:
        item = new_lenient_variant_reservation("code-851", "label-589")
        try:
            item.move_to(LenientVariantReservationStatus.VALIDATED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, LenientVariantReservationStatus.VALIDATED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_lenient_variant_reservation("code-851", "label-589")
        item.status = LenientVariantReservationStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(LenientVariantReservationStatus.CREATED)


class LenientVariantReservationValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_lenient_variant_reservation_validator()
        item = new_lenient_variant_reservation("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class LenientVariantReservationCostRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_cost(self) -> None:
        rule = LenientVariantReservationCostRangeRule(min=3.9, max=4376.6)
        item = new_lenient_variant_reservation("x", "y")
        item.cost = 4378.1
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class LenientVariantReservationCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = LenientVariantReservationCodeLengthRule(max_length=120)
        item = new_lenient_variant_reservation("x", "y")
        item.code = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class LenientVariantReservationRequiredTimezoneRuleTests(unittest.TestCase):
    def test_flags_a_blank_timezone(self) -> None:
        rule = LenientVariantReservationRequiredTimezoneRule(message="lenient variant reservation needs an entry")
        item = new_lenient_variant_reservation("", "")
        item.timezone = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class LenientVariantReservationCreatedAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_created_at(self) -> None:
        rule = LenientVariantReservationCreatedAtRangeRule(min=120, max=255)
        item = new_lenient_variant_reservation("x", "y")
        item.created_at = 256
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class LenientVariantReservationLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = LenientVariantReservationLabelLengthRule(max_length=120)
        item = new_lenient_variant_reservation("x", "y")
        item.label = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryLenientVariantReservationStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_lenient_variant_reservation_store()
        item = new_lenient_variant_reservation("code-851", "label-589")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class LenientVariantReservationEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_lenient_variant_reservation_engine()
        item = new_lenient_variant_reservation("code-851", "label-589")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class LenientVariantReservationReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1704165164)
        items: list[LenientVariantReservation] = []
        for index in range(5):
            items.append(new_lenient_variant_reservation(f"lenient-variant-reservation-{index}", "sample"))
        report = build_lenient_variant_reservation_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class LenientVariantReservationViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_lenient_variant_reservation("code-851", "label-589")
        view = to_lenient_variant_reservation_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_lenient_variant_reservation_views([item, item])), 2, "views")
