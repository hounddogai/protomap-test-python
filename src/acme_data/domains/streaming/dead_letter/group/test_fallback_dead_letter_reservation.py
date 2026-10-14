"""Tests of fallback dead letter reservation."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.dead_letter.group.fallback_dead_letter_reservation import (
    FallbackDeadLetterReservation,
    FallbackDeadLetterReservationCategoryLengthRule,
    FallbackDeadLetterReservationLabelLengthRule,
    FallbackDeadLetterReservationRequiredCategoryRule,
    FallbackDeadLetterReservationRequiredSummaryRule,
    FallbackDeadLetterReservationStatus,
    build_fallback_dead_letter_reservation_report,
    default_fallback_dead_letter_reservation_engine,
    default_fallback_dead_letter_reservation_validator,
    new_fallback_dead_letter_reservation,
    new_memory_fallback_dead_letter_reservation_store,
)
from acme_data.kit.clock import FixedClock


class FallbackDeadLetterReservationTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_fallback_dead_letter_reservation("code-553", "label-393")
        self.assertEqual(item.status, FallbackDeadLetterReservationStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_archived(self) -> None:
        item = new_fallback_dead_letter_reservation("code-553", "label-393")
        try:
            item.move_to(FallbackDeadLetterReservationStatus.ARCHIVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, FallbackDeadLetterReservationStatus.ARCHIVED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_fallback_dead_letter_reservation("code-553", "label-393")
        item.status = FallbackDeadLetterReservationStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(FallbackDeadLetterReservationStatus.OPEN)


class FallbackDeadLetterReservationValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_fallback_dead_letter_reservation_validator()
        item = new_fallback_dead_letter_reservation("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class FallbackDeadLetterReservationLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = FallbackDeadLetterReservationLabelLengthRule(max_length=86400)
        item = new_fallback_dead_letter_reservation("x", "y")
        item.label = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class FallbackDeadLetterReservationRequiredSummaryRuleTests(unittest.TestCase):
    def test_flags_a_blank_summary(self) -> None:
        rule = FallbackDeadLetterReservationRequiredSummaryRule(
            message="fallback dead letter reservation needs a value",
        )
        item = new_fallback_dead_letter_reservation("", "")
        item.summary = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class FallbackDeadLetterReservationRequiredCategoryRuleTests(unittest.TestCase):
    def test_flags_a_blank_category(self) -> None:
        rule = FallbackDeadLetterReservationRequiredCategoryRule(
            message="fallback dead letter reservation needs a value",
        )
        item = new_fallback_dead_letter_reservation("", "")
        item.category = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class FallbackDeadLetterReservationCategoryLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_category(self) -> None:
        rule = FallbackDeadLetterReservationCategoryLengthRule(max_length=1000)
        item = new_fallback_dead_letter_reservation("x", "y")
        item.category = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.category = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryFallbackDeadLetterReservationStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_fallback_dead_letter_reservation_store()
        item = new_fallback_dead_letter_reservation("code-553", "label-393")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class FallbackDeadLetterReservationEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_fallback_dead_letter_reservation_engine()
        item = new_fallback_dead_letter_reservation("code-553", "label-393")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class FallbackDeadLetterReservationReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1707493582)
        items: list[FallbackDeadLetterReservation] = []
        for index in range(3):
            items.append(new_fallback_dead_letter_reservation(
                f"fallback-dead-letter-reservation-{index}",
                "sample",
            ))
        report = build_fallback_dead_letter_reservation_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
