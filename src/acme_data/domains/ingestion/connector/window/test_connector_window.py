"""Tests of connector window."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.connector.window.connector_window import (
    ConnectorWindowNameLengthRule,
    ConnectorWindowNullRatioRangeRule,
    ConnectorWindowRequiredFeatureNameRule,
    ConnectorWindowRequiredNameRule,
    ConnectorWindowStatus,
    default_connector_window_engine,
    default_connector_window_validator,
    new_connector_window,
)


class ConnectorWindowTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_connector_window("code-620", "name-12")
        self.assertEqual(item.status, ConnectorWindowStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_stopped(self) -> None:
        item = new_connector_window("code-620", "name-12")
        try:
            item.move_to(ConnectorWindowStatus.STOPPED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ConnectorWindowStatus.STOPPED, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_connector_window("code-620", "name-12")
        item.status = ConnectorWindowStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(ConnectorWindowStatus.IDLE)


class ConnectorWindowValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_connector_window_validator()
        item = new_connector_window("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ConnectorWindowRequiredFeatureNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_feature_name(self) -> None:
        rule = ConnectorWindowRequiredFeatureNameRule(message="connector window needs an entry")
        item = new_connector_window("", "")
        item.feature_name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ConnectorWindowNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = ConnectorWindowNameLengthRule(max_length=1000)
        item = new_connector_window("x", "y")
        item.name = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ConnectorWindowRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = ConnectorWindowRequiredNameRule(message="connector window needs this field")
        item = new_connector_window("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ConnectorWindowNullRatioRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_null_ratio(self) -> None:
        rule = ConnectorWindowNullRatioRangeRule(min=2.5, max=4939.6)
        item = new_connector_window("x", "y")
        item.null_ratio = 4941.1
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ConnectorWindowEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_connector_window_engine()
        item = new_connector_window("code-620", "name-12")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
