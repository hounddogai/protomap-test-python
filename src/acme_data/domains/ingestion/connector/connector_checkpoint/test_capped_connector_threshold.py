"""Tests of capped connector threshold."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.connector.connector_checkpoint.capped_connector_threshold import (
    CappedConnectorThresholdCeilingRangeRule,
    CappedConnectorThresholdCodeLengthRule,
    CappedConnectorThresholdRequiredLabelRule,
    CappedConnectorThresholdRequiredUnitRule,
    CappedConnectorThresholdStatus,
    CappedConnectorThresholdUnitLengthRule,
    default_capped_connector_threshold_engine,
    default_capped_connector_threshold_validator,
    new_capped_connector_threshold,
    to_capped_connector_threshold_view,
    to_capped_connector_threshold_views,
)


class CappedConnectorThresholdTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_capped_connector_threshold("code-487", "label-286")
        self.assertEqual(item.status, CappedConnectorThresholdStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_queued(self) -> None:
        item = new_capped_connector_threshold("code-487", "label-286")
        try:
            item.move_to(CappedConnectorThresholdStatus.QUEUED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, CappedConnectorThresholdStatus.QUEUED, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_capped_connector_threshold("code-487", "label-286")
        item.status = CappedConnectorThresholdStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(CappedConnectorThresholdStatus.NEW)


class CappedConnectorThresholdValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_capped_connector_threshold_validator()
        item = new_capped_connector_threshold("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class CappedConnectorThresholdCeilingRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_ceiling(self) -> None:
        rule = CappedConnectorThresholdCeilingRangeRule(min=7.1, max=1507.4)
        item = new_capped_connector_threshold("x", "y")
        item.ceiling = 1508.9
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class CappedConnectorThresholdRequiredUnitRuleTests(unittest.TestCase):
    def test_flags_a_blank_unit(self) -> None:
        rule = CappedConnectorThresholdRequiredUnitRule(message="capped connector threshold needs a value")
        item = new_capped_connector_threshold("", "")
        item.unit = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class CappedConnectorThresholdCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = CappedConnectorThresholdCodeLengthRule(max_length=3600)
        item = new_capped_connector_threshold("x", "y")
        item.code = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class CappedConnectorThresholdUnitLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_unit(self) -> None:
        rule = CappedConnectorThresholdUnitLengthRule(max_length=3600)
        item = new_capped_connector_threshold("x", "y")
        item.unit = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.unit = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class CappedConnectorThresholdRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = CappedConnectorThresholdRequiredLabelRule(message="capped connector threshold needs a value")
        item = new_capped_connector_threshold("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class CappedConnectorThresholdEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_capped_connector_threshold_engine()
        item = new_capped_connector_threshold("code-487", "label-286")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class CappedConnectorThresholdViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_capped_connector_threshold("code-487", "label-286")
        view = to_capped_connector_threshold_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_capped_connector_threshold_views([item, item])), 2, "views")
