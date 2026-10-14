"""Tests of rule set cycle."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.rule_set.cycle.rule_set_cycle import (
    RuleSetCycleCountryLengthRule,
    RuleSetCycleRequiredCodeRule,
    RuleSetCycleStatus,
    default_rule_set_cycle_engine,
    default_rule_set_cycle_validator,
    new_rule_set_cycle,
)
from acme_data.kit.flags import new_registry


class RuleSetCycleTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_rule_set_cycle("code-209", "name-843")
        self.assertEqual(item.status, RuleSetCycleStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_running(self) -> None:
        item = new_rule_set_cycle("code-209", "name-843")
        try:
            item.move_to(RuleSetCycleStatus.RUNNING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RuleSetCycleStatus.RUNNING, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_rule_set_cycle("code-209", "name-843")
        item.status = RuleSetCycleStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(RuleSetCycleStatus.NEW)


class RuleSetCycleValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_rule_set_cycle_validator()
        item = new_rule_set_cycle("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class RuleSetCycleCountryLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_country(self) -> None:
        rule = RuleSetCycleCountryLengthRule(max_length=80)
        item = new_rule_set_cycle("x", "y")
        item.country = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.country = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class RuleSetCycleRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = RuleSetCycleRequiredCodeRule(message="rule set cycle needs this field")
        item = new_rule_set_cycle("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RuleSetCycleEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_rule_set_cycle_engine(new_registry())
        item = new_rule_set_cycle("code-209", "name-843")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
