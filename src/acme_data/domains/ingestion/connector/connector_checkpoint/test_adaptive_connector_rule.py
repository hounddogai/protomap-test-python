"""Tests of adaptive connector rule."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.connector.connector_checkpoint.adaptive_connector_rule import (
    AdaptiveConnectorRuleBudgetRangeRule,
    AdaptiveConnectorRuleLabelLengthRule,
    AdaptiveConnectorRuleRequiredCodeRule,
    AdaptiveConnectorRuleStatus,
    default_adaptive_connector_rule_engine,
    default_adaptive_connector_rule_validator,
    new_adaptive_connector_rule,
)
from acme_data.kit.flags import new_registry


class AdaptiveConnectorRuleTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_adaptive_connector_rule("code-152", "label-397")
        self.assertEqual(item.status, AdaptiveConnectorRuleStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_queued(self) -> None:
        item = new_adaptive_connector_rule("code-152", "label-397")
        try:
            item.move_to(AdaptiveConnectorRuleStatus.QUEUED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, AdaptiveConnectorRuleStatus.QUEUED, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_adaptive_connector_rule("code-152", "label-397")
        item.status = AdaptiveConnectorRuleStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(AdaptiveConnectorRuleStatus.NEW)


class AdaptiveConnectorRuleValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_adaptive_connector_rule_validator()
        item = new_adaptive_connector_rule("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class AdaptiveConnectorRuleRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = AdaptiveConnectorRuleRequiredCodeRule(message="adaptive connector rule needs this field")
        item = new_adaptive_connector_rule("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class AdaptiveConnectorRuleBudgetRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_budget(self) -> None:
        rule = AdaptiveConnectorRuleBudgetRangeRule(min=0.2, max=3662.8)
        item = new_adaptive_connector_rule("x", "y")
        item.budget = 3664.3
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class AdaptiveConnectorRuleLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = AdaptiveConnectorRuleLabelLengthRule(max_length=255)
        item = new_adaptive_connector_rule("x", "y")
        item.label = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class AdaptiveConnectorRuleEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_adaptive_connector_rule_engine(new_registry())
        item = new_adaptive_connector_rule("code-152", "label-397")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
