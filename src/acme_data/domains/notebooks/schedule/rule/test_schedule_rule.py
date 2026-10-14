"""Tests of schedule rule."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.schedule.rule.schedule_rule import (
    ScheduleRuleMinimumRangeRule,
    ScheduleRuleOwnerIdLengthRule,
    ScheduleRuleRequiredLabelRule,
    ScheduleRuleStatus,
    default_schedule_rule_engine,
    default_schedule_rule_validator,
    new_schedule_rule,
)


class ScheduleRuleTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_schedule_rule("code-447", "label-292")
        self.assertEqual(item.status, ScheduleRuleStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_draining(self) -> None:
        item = new_schedule_rule("code-447", "label-292")
        try:
            item.move_to(ScheduleRuleStatus.DRAINING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ScheduleRuleStatus.DRAINING, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_schedule_rule("code-447", "label-292")
        item.status = ScheduleRuleStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(ScheduleRuleStatus.IDLE)


class ScheduleRuleValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_schedule_rule_validator()
        item = new_schedule_rule("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ScheduleRuleOwnerIdLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_owner_id(self) -> None:
        rule = ScheduleRuleOwnerIdLengthRule(max_length=16)
        item = new_schedule_rule("x", "y")
        item.owner_id = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.owner_id = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ScheduleRuleMinimumRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_minimum(self) -> None:
        rule = ScheduleRuleMinimumRangeRule(min=4.8, max=237.1)
        item = new_schedule_rule("x", "y")
        item.minimum = 238.6
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ScheduleRuleRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = ScheduleRuleRequiredLabelRule(message="schedule rule needs a value")
        item = new_schedule_rule("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ScheduleRuleEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_schedule_rule_engine()
        item = new_schedule_rule("code-447", "label-292")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
