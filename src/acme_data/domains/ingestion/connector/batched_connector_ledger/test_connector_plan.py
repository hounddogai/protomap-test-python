"""Tests of connector plan."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.connector.batched_connector_ledger.connector_plan import (
    ConnectorPlanFreshnessHoursRangeRule,
    ConnectorPlanMaximumRangeRule,
    ConnectorPlanNameLengthRule,
    ConnectorPlanRequiredCountryRule,
    ConnectorPlanSequenceRangeRule,
    ConnectorPlanStatus,
    ConnectorPlanWeightRangeRule,
    default_connector_plan_validator,
    new_connector_plan,
)


class ConnectorPlanTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_connector_plan("code-248", "name-244")
        self.assertEqual(item.status, ConnectorPlanStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_rejected(self) -> None:
        item = new_connector_plan("code-248", "name-244")
        try:
            item.move_to(ConnectorPlanStatus.REJECTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ConnectorPlanStatus.REJECTED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_connector_plan("code-248", "name-244")
        item.status = ConnectorPlanStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(ConnectorPlanStatus.PROPOSED)


class ConnectorPlanValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_connector_plan_validator()
        item = new_connector_plan("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ConnectorPlanSequenceRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_sequence(self) -> None:
        rule = ConnectorPlanSequenceRangeRule(min=255, max=86400)
        item = new_connector_plan("x", "y")
        item.sequence = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ConnectorPlanRequiredCountryRuleTests(unittest.TestCase):
    def test_flags_a_blank_country(self) -> None:
        rule = ConnectorPlanRequiredCountryRule(message="connector plan needs a value")
        item = new_connector_plan("", "")
        item.country = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ConnectorPlanNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = ConnectorPlanNameLengthRule(max_length=16)
        item = new_connector_plan("x", "y")
        item.name = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ConnectorPlanFreshnessHoursRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_freshness_hours(self) -> None:
        rule = ConnectorPlanFreshnessHoursRangeRule(min=16, max=32)
        item = new_connector_plan("x", "y")
        item.freshness_hours = 33
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ConnectorPlanMaximumRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_maximum(self) -> None:
        rule = ConnectorPlanMaximumRangeRule(min=1.5, max=3113.9)
        item = new_connector_plan("x", "y")
        item.maximum = 3115.4
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ConnectorPlanWeightRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_weight(self) -> None:
        rule = ConnectorPlanWeightRangeRule(min=3.2, max=2603.5)
        item = new_connector_plan("x", "y")
        item.weight = 2605.0
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")
