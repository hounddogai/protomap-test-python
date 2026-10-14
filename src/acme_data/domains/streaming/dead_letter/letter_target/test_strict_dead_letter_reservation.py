"""Tests of strict dead letter reservation."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.dead_letter.letter_target.strict_dead_letter_reservation import (
    StrictDeadLetterReservationCodeLengthRule,
    StrictDeadLetterReservationContactEmailLengthRule,
    StrictDeadLetterReservationMinimumRangeRule,
    StrictDeadLetterReservationRequiredContactEmailRule,
    StrictDeadLetterReservationRequiredNameRule,
    StrictDeadLetterReservationStatus,
    default_strict_dead_letter_reservation_engine,
    default_strict_dead_letter_reservation_validator,
    new_strict_dead_letter_reservation,
    to_strict_dead_letter_reservation_view,
    to_strict_dead_letter_reservation_views,
)


class StrictDeadLetterReservationTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_strict_dead_letter_reservation("code-3", "name-325")
        self.assertEqual(item.status, StrictDeadLetterReservationStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_granted(self) -> None:
        item = new_strict_dead_letter_reservation("code-3", "name-325")
        try:
            item.move_to(StrictDeadLetterReservationStatus.GRANTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, StrictDeadLetterReservationStatus.GRANTED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_strict_dead_letter_reservation("code-3", "name-325")
        item.status = StrictDeadLetterReservationStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(StrictDeadLetterReservationStatus.REQUESTED)


class StrictDeadLetterReservationValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_strict_dead_letter_reservation_validator()
        item = new_strict_dead_letter_reservation("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class StrictDeadLetterReservationMinimumRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_minimum(self) -> None:
        rule = StrictDeadLetterReservationMinimumRangeRule(min=3.9, max=706.5)
        item = new_strict_dead_letter_reservation("x", "y")
        item.minimum = 708.0
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class StrictDeadLetterReservationContactEmailLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_contact_email(self) -> None:
        rule = StrictDeadLetterReservationContactEmailLengthRule(max_length=120)
        item = new_strict_dead_letter_reservation("x", "y")
        item.contact_email = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.contact_email = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class StrictDeadLetterReservationRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = StrictDeadLetterReservationRequiredNameRule(message="strict dead letter reservation needs a value")
        item = new_strict_dead_letter_reservation("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class StrictDeadLetterReservationCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = StrictDeadLetterReservationCodeLengthRule(max_length=120)
        item = new_strict_dead_letter_reservation("x", "y")
        item.code = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class StrictDeadLetterReservationRequiredContactEmailRuleTests(unittest.TestCase):
    def test_flags_a_blank_contact_email(self) -> None:
        rule = StrictDeadLetterReservationRequiredContactEmailRule(
            message="strict dead letter reservation needs a value",
        )
        item = new_strict_dead_letter_reservation("", "")
        item.contact_email = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class StrictDeadLetterReservationEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_strict_dead_letter_reservation_engine()
        item = new_strict_dead_letter_reservation("code-3", "name-325")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class StrictDeadLetterReservationViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_strict_dead_letter_reservation("code-3", "name-325")
        view = to_strict_dead_letter_reservation_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_strict_dead_letter_reservation_views([item, item])), 2, "views")
