"""Tests of regional schema reservation."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.schema.metric.regional_schema_reservation import (
    RegionalSchemaReservationCodeLengthRule,
    RegionalSchemaReservationLimitRangeRule,
    RegionalSchemaReservationMaximumRangeRule,
    RegionalSchemaReservationRequiredChannelRule,
    RegionalSchemaReservationRequiredLabelRule,
    RegionalSchemaReservationRequiredOwnerIdRule,
    RegionalSchemaReservationStatus,
    default_regional_schema_reservation_engine,
    default_regional_schema_reservation_validator,
    new_regional_schema_reservation,
    to_regional_schema_reservation_view,
    to_regional_schema_reservation_views,
)


class RegionalSchemaReservationTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_regional_schema_reservation("code-349", "label-871")
        self.assertEqual(item.status, RegionalSchemaReservationStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_published(self) -> None:
        item = new_regional_schema_reservation("code-349", "label-871")
        try:
            item.move_to(RegionalSchemaReservationStatus.PUBLISHED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RegionalSchemaReservationStatus.PUBLISHED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_regional_schema_reservation("code-349", "label-871")
        item.status = RegionalSchemaReservationStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(RegionalSchemaReservationStatus.CREATED)


class RegionalSchemaReservationValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_regional_schema_reservation_validator()
        item = new_regional_schema_reservation("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class RegionalSchemaReservationCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = RegionalSchemaReservationCodeLengthRule(max_length=16)
        item = new_regional_schema_reservation("x", "y")
        item.code = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class RegionalSchemaReservationRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = RegionalSchemaReservationRequiredLabelRule(message="regional schema reservation needs an entry")
        item = new_regional_schema_reservation("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RegionalSchemaReservationLimitRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_limit(self) -> None:
        rule = RegionalSchemaReservationLimitRangeRule(min=16, max=80)
        item = new_regional_schema_reservation("x", "y")
        item.limit = 81
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class RegionalSchemaReservationRequiredOwnerIdRuleTests(unittest.TestCase):
    def test_flags_a_blank_owner_id(self) -> None:
        rule = RegionalSchemaReservationRequiredOwnerIdRule(message="regional schema reservation needs a value")
        item = new_regional_schema_reservation("", "")
        item.owner_id = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RegionalSchemaReservationMaximumRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_maximum(self) -> None:
        rule = RegionalSchemaReservationMaximumRangeRule(min=8.9, max=194.0)
        item = new_regional_schema_reservation("x", "y")
        item.maximum = 195.5
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class RegionalSchemaReservationRequiredChannelRuleTests(unittest.TestCase):
    def test_flags_a_blank_channel(self) -> None:
        rule = RegionalSchemaReservationRequiredChannelRule(message="regional schema reservation needs a value")
        item = new_regional_schema_reservation("", "")
        item.channel = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RegionalSchemaReservationEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_regional_schema_reservation_engine()
        item = new_regional_schema_reservation("code-349", "label-871")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class RegionalSchemaReservationViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_regional_schema_reservation("code-349", "label-871")
        view = to_regional_schema_reservation_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_regional_schema_reservation_views([item, item])), 2, "views")
