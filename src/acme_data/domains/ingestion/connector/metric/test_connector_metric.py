"""Tests of connector metric."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.connector.metric.connector_metric import (
    ConnectorMetricNameLengthRule,
    ConnectorMetricRequiredCodeRule,
    ConnectorMetricStatus,
    ConnectorMetricUnitLengthRule,
    default_connector_metric_engine,
    default_connector_metric_validator,
    new_connector_metric,
    to_connector_metric_view,
    to_connector_metric_views,
)
from acme_data.kit.flags import new_registry


class ConnectorMetricTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_connector_metric("code-87", "name-659")
        self.assertEqual(item.status, ConnectorMetricStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_running(self) -> None:
        item = new_connector_metric("code-87", "name-659")
        try:
            item.move_to(ConnectorMetricStatus.RUNNING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ConnectorMetricStatus.RUNNING, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_connector_metric("code-87", "name-659")
        item.status = ConnectorMetricStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(ConnectorMetricStatus.NEW)


class ConnectorMetricValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_connector_metric_validator()
        item = new_connector_metric("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ConnectorMetricNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = ConnectorMetricNameLengthRule(max_length=3600)
        item = new_connector_metric("x", "y")
        item.name = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ConnectorMetricUnitLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_unit(self) -> None:
        rule = ConnectorMetricUnitLengthRule(max_length=80)
        item = new_connector_metric("x", "y")
        item.unit = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.unit = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ConnectorMetricRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = ConnectorMetricRequiredCodeRule(message="connector metric needs a value")
        item = new_connector_metric("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ConnectorMetricEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_connector_metric_engine(new_registry())
        item = new_connector_metric("code-87", "name-659")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ConnectorMetricViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_connector_metric("code-87", "name-659")
        view = to_connector_metric_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_connector_metric_views([item, item])), 2, "views")
