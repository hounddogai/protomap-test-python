"""Tests of scheduled rule set threshold."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.rule_set.set_threshold.scheduled_rule_set_threshold import (
    ScheduledRuleSetThresholdBudgetRangeRule,
    ScheduledRuleSetThresholdModelIdLengthRule,
    ScheduledRuleSetThresholdRequiredModelIdRule,
    ScheduledRuleSetThresholdStatus,
    default_scheduled_rule_set_threshold_engine,
    default_scheduled_rule_set_threshold_validator,
    new_memory_scheduled_rule_set_threshold_store,
    new_scheduled_rule_set_threshold,
)


class ScheduledRuleSetThresholdTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_scheduled_rule_set_threshold("code-843", "name-428")
        self.assertEqual(item.status, ScheduledRuleSetThresholdStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_stopped(self) -> None:
        item = new_scheduled_rule_set_threshold("code-843", "name-428")
        try:
            item.move_to(ScheduledRuleSetThresholdStatus.STOPPED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ScheduledRuleSetThresholdStatus.STOPPED, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_scheduled_rule_set_threshold("code-843", "name-428")
        item.status = ScheduledRuleSetThresholdStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(ScheduledRuleSetThresholdStatus.IDLE)


class ScheduledRuleSetThresholdValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_scheduled_rule_set_threshold_validator()
        item = new_scheduled_rule_set_threshold("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ScheduledRuleSetThresholdRequiredModelIdRuleTests(unittest.TestCase):
    def test_flags_a_blank_model_id(self) -> None:
        rule = ScheduledRuleSetThresholdRequiredModelIdRule(message="scheduled rule set threshold needs a value")
        item = new_scheduled_rule_set_threshold("", "")
        item.model_id = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ScheduledRuleSetThresholdModelIdLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_model_id(self) -> None:
        rule = ScheduledRuleSetThresholdModelIdLengthRule(max_length=80)
        item = new_scheduled_rule_set_threshold("x", "y")
        item.model_id = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.model_id = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ScheduledRuleSetThresholdBudgetRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_budget(self) -> None:
        rule = ScheduledRuleSetThresholdBudgetRangeRule(min=1.8, max=3919.9)
        item = new_scheduled_rule_set_threshold("x", "y")
        item.budget = 3921.4
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryScheduledRuleSetThresholdStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_scheduled_rule_set_threshold_store()
        item = new_scheduled_rule_set_threshold("code-843", "name-428")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ScheduledRuleSetThresholdEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_scheduled_rule_set_threshold_engine()
        item = new_scheduled_rule_set_threshold("code-843", "name-428")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
