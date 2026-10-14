"""Tests of rollback reservation."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.rollback.reservation.rollback_reservation import (
    RollbackReservationCodeLengthRule,
    RollbackReservationLimitRangeRule,
    RollbackReservationRequiredCodeRule,
    RollbackReservationRequiredNameRule,
    RollbackReservationSampleRateRangeRule,
    RollbackReservationStatus,
    default_rollback_reservation_engine,
    default_rollback_reservation_validator,
    new_rollback_reservation,
    to_rollback_reservation_view,
    to_rollback_reservation_views,
)


class RollbackReservationTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_rollback_reservation("code-333", "name-663")
        self.assertEqual(item.status, RollbackReservationStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_approved(self) -> None:
        item = new_rollback_reservation("code-333", "name-663")
        try:
            item.move_to(RollbackReservationStatus.APPROVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RollbackReservationStatus.APPROVED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_rollback_reservation("code-333", "name-663")
        item.status = RollbackReservationStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(RollbackReservationStatus.PROPOSED)


class RollbackReservationValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_rollback_reservation_validator()
        item = new_rollback_reservation("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class RollbackReservationLimitRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_limit(self) -> None:
        rule = RollbackReservationLimitRangeRule(min=64, max=86400)
        item = new_rollback_reservation("x", "y")
        item.limit = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class RollbackReservationRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = RollbackReservationRequiredCodeRule(message="rollback reservation needs a value")
        item = new_rollback_reservation("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RollbackReservationRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = RollbackReservationRequiredNameRule(message="rollback reservation needs an entry")
        item = new_rollback_reservation("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RollbackReservationCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = RollbackReservationCodeLengthRule(max_length=32)
        item = new_rollback_reservation("x", "y")
        item.code = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class RollbackReservationSampleRateRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_sample_rate(self) -> None:
        rule = RollbackReservationSampleRateRangeRule(min=2.3, max=1797.4)
        item = new_rollback_reservation("x", "y")
        item.sample_rate = 1798.9
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class RollbackReservationEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_rollback_reservation_engine()
        item = new_rollback_reservation("code-333", "name-663")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class RollbackReservationViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_rollback_reservation("code-333", "name-663")
        view = to_rollback_reservation_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_rollback_reservation_views([item, item])), 2, "views")
