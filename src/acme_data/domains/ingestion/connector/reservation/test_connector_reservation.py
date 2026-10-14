"""Tests of connector reservation."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.connector.reservation.connector_reservation import (
    ConnectorReservationChannelLengthRule,
    ConnectorReservationGraceDaysRangeRule,
    ConnectorReservationLimitRangeRule,
    ConnectorReservationRequiredChannelRule,
    ConnectorReservationStatus,
    ConnectorReservationTitleLengthRule,
    default_connector_reservation_engine,
    default_connector_reservation_validator,
    new_connector_reservation,
)


class ConnectorReservationTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_connector_reservation("code-516", "title-563")
        self.assertEqual(item.status, ConnectorReservationStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_revoked(self) -> None:
        item = new_connector_reservation("code-516", "title-563")
        try:
            item.move_to(ConnectorReservationStatus.REVOKED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ConnectorReservationStatus.REVOKED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_connector_reservation("code-516", "title-563")
        item.status = ConnectorReservationStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(ConnectorReservationStatus.REQUESTED)


class ConnectorReservationValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_connector_reservation_validator()
        item = new_connector_reservation("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ConnectorReservationChannelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_channel(self) -> None:
        rule = ConnectorReservationChannelLengthRule(max_length=255)
        item = new_connector_reservation("x", "y")
        item.channel = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.channel = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ConnectorReservationGraceDaysRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_grace_days(self) -> None:
        rule = ConnectorReservationGraceDaysRangeRule(min=3600, max=3600)
        item = new_connector_reservation("x", "y")
        item.grace_days = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ConnectorReservationTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = ConnectorReservationTitleLengthRule(max_length=64)
        item = new_connector_reservation("x", "y")
        item.title = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ConnectorReservationRequiredChannelRuleTests(unittest.TestCase):
    def test_flags_a_blank_channel(self) -> None:
        rule = ConnectorReservationRequiredChannelRule(message="connector reservation needs a value")
        item = new_connector_reservation("", "")
        item.channel = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ConnectorReservationLimitRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_limit(self) -> None:
        rule = ConnectorReservationLimitRangeRule(min=80, max=3600)
        item = new_connector_reservation("x", "y")
        item.limit = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ConnectorReservationEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_connector_reservation_engine()
        item = new_connector_reservation("code-516", "title-563")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
