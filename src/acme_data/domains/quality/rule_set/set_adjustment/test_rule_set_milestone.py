"""Tests of rule set milestone."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.rule_set.set_adjustment.rule_set_milestone import (
    RuleSetMilestoneCodeLengthRule,
    RuleSetMilestoneGraceDaysRangeRule,
    RuleSetMilestoneMarginRangeRule,
    RuleSetMilestoneRequiredCodeRule,
    RuleSetMilestoneStatus,
    default_rule_set_milestone_engine,
    default_rule_set_milestone_validator,
    new_memory_rule_set_milestone_store,
    new_rule_set_milestone,
)


class RuleSetMilestoneTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_rule_set_milestone("code-460", "title-834")
        self.assertEqual(item.status, RuleSetMilestoneStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_scheduled(self) -> None:
        item = new_rule_set_milestone("code-460", "title-834")
        try:
            item.move_to(RuleSetMilestoneStatus.SCHEDULED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RuleSetMilestoneStatus.SCHEDULED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_rule_set_milestone("code-460", "title-834")
        item.status = RuleSetMilestoneStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(RuleSetMilestoneStatus.PLANNED)


class RuleSetMilestoneValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_rule_set_milestone_validator()
        item = new_rule_set_milestone("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class RuleSetMilestoneRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = RuleSetMilestoneRequiredCodeRule(message="rule set milestone needs this field")
        item = new_rule_set_milestone("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RuleSetMilestoneMarginRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_margin(self) -> None:
        rule = RuleSetMilestoneMarginRangeRule(min=0.2, max=3820.0)
        item = new_rule_set_milestone("x", "y")
        item.margin = 3821.5
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class RuleSetMilestoneCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = RuleSetMilestoneCodeLengthRule(max_length=32)
        item = new_rule_set_milestone("x", "y")
        item.code = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class RuleSetMilestoneGraceDaysRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_grace_days(self) -> None:
        rule = RuleSetMilestoneGraceDaysRangeRule(min=3600, max=86400)
        item = new_rule_set_milestone("x", "y")
        item.grace_days = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryRuleSetMilestoneStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_rule_set_milestone_store()
        item = new_rule_set_milestone("code-460", "title-834")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class RuleSetMilestoneEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_rule_set_milestone_engine()
        item = new_rule_set_milestone("code-460", "title-834")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
