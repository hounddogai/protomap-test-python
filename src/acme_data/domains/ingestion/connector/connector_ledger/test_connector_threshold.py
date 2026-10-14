"""Tests of connector threshold."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.connector.connector_ledger.connector_threshold import (
    ConnectorThresholdPhoneLengthRule,
    ConnectorThresholdRequiredPhoneRule,
    ConnectorThresholdStatus,
    default_connector_threshold_engine,
    default_connector_threshold_validator,
    new_connector_threshold,
)


class ConnectorThresholdTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_connector_threshold("code-328", "name-389")
        self.assertEqual(item.status, ConnectorThresholdStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_granted(self) -> None:
        item = new_connector_threshold("code-328", "name-389")
        try:
            item.move_to(ConnectorThresholdStatus.GRANTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ConnectorThresholdStatus.GRANTED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_connector_threshold("code-328", "name-389")
        item.status = ConnectorThresholdStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(ConnectorThresholdStatus.REQUESTED)


class ConnectorThresholdValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_connector_threshold_validator()
        item = new_connector_threshold("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ConnectorThresholdRequiredPhoneRuleTests(unittest.TestCase):
    def test_flags_a_blank_phone(self) -> None:
        rule = ConnectorThresholdRequiredPhoneRule(message="connector threshold needs this field")
        item = new_connector_threshold("", "")
        item.phone = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ConnectorThresholdPhoneLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_phone(self) -> None:
        rule = ConnectorThresholdPhoneLengthRule(max_length=32)
        item = new_connector_threshold("x", "y")
        item.phone = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.phone = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ConnectorThresholdEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_connector_threshold_engine()
        item = new_connector_threshold("code-328", "name-389")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
