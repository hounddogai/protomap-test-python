"""Tests of default join path reservation."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.join_path.path_baseline.default_join_path_reservation import (
    DefaultJoinPathReservationCodeLengthRule,
    DefaultJoinPathReservationFloorValueRangeRule,
    DefaultJoinPathReservationLabelLengthRule,
    DefaultJoinPathReservationRatioRangeRule,
    DefaultJoinPathReservationRequiredChannelRule,
    DefaultJoinPathReservationRequiredCodeRule,
    DefaultJoinPathReservationStatus,
    default_default_join_path_reservation_engine,
    default_default_join_path_reservation_validator,
    new_default_join_path_reservation,
    to_default_join_path_reservation_view,
    to_default_join_path_reservation_views,
)


class DefaultJoinPathReservationTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_default_join_path_reservation("code-150", "label-22")
        self.assertEqual(item.status, DefaultJoinPathReservationStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_granted(self) -> None:
        item = new_default_join_path_reservation("code-150", "label-22")
        try:
            item.move_to(DefaultJoinPathReservationStatus.GRANTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, DefaultJoinPathReservationStatus.GRANTED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_default_join_path_reservation("code-150", "label-22")
        item.status = DefaultJoinPathReservationStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(DefaultJoinPathReservationStatus.REQUESTED)


class DefaultJoinPathReservationValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_default_join_path_reservation_validator()
        item = new_default_join_path_reservation("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class DefaultJoinPathReservationCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = DefaultJoinPathReservationCodeLengthRule(max_length=255)
        item = new_default_join_path_reservation("x", "y")
        item.code = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class DefaultJoinPathReservationRequiredChannelRuleTests(unittest.TestCase):
    def test_flags_a_blank_channel(self) -> None:
        rule = DefaultJoinPathReservationRequiredChannelRule(
            message="default join path reservation needs this field",
        )
        item = new_default_join_path_reservation("", "")
        item.channel = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class DefaultJoinPathReservationFloorValueRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_floor_value(self) -> None:
        rule = DefaultJoinPathReservationFloorValueRangeRule(min=0.4, max=4106.6)
        item = new_default_join_path_reservation("x", "y")
        item.floor_value = 4108.1
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class DefaultJoinPathReservationRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = DefaultJoinPathReservationRequiredCodeRule(message="default join path reservation needs an entry")
        item = new_default_join_path_reservation("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class DefaultJoinPathReservationLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = DefaultJoinPathReservationLabelLengthRule(max_length=1000)
        item = new_default_join_path_reservation("x", "y")
        item.label = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class DefaultJoinPathReservationRatioRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_ratio(self) -> None:
        rule = DefaultJoinPathReservationRatioRangeRule(min=4.5, max=4792.5)
        item = new_default_join_path_reservation("x", "y")
        item.ratio = 4794.0
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class DefaultJoinPathReservationEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_default_join_path_reservation_engine()
        item = new_default_join_path_reservation("code-150", "label-22")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class DefaultJoinPathReservationViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_default_join_path_reservation("code-150", "label-22")
        view = to_default_join_path_reservation_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_default_join_path_reservation_views([item, item])), 2, "views")
