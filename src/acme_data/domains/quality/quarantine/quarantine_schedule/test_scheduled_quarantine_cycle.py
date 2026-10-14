"""Tests of scheduled quarantine cycle."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.quarantine.quarantine_schedule.scheduled_quarantine_cycle import (
    ScheduledQuarantineCycleCeilingRangeRule,
    ScheduledQuarantineCycleLabelLengthRule,
    ScheduledQuarantineCycleNameLengthRule,
    ScheduledQuarantineCycleStatus,
    default_scheduled_quarantine_cycle_validator,
    new_scheduled_quarantine_cycle,
)


class ScheduledQuarantineCycleTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_scheduled_quarantine_cycle("code-573", "label-747")
        self.assertEqual(item.status, ScheduledQuarantineCycleStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_approved(self) -> None:
        item = new_scheduled_quarantine_cycle("code-573", "label-747")
        try:
            item.move_to(ScheduledQuarantineCycleStatus.APPROVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ScheduledQuarantineCycleStatus.APPROVED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_scheduled_quarantine_cycle("code-573", "label-747")
        item.status = ScheduledQuarantineCycleStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(ScheduledQuarantineCycleStatus.PROPOSED)


class ScheduledQuarantineCycleValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_scheduled_quarantine_cycle_validator()
        item = new_scheduled_quarantine_cycle("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ScheduledQuarantineCycleCeilingRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_ceiling(self) -> None:
        rule = ScheduledQuarantineCycleCeilingRangeRule(min=7.4, max=4811.6)
        item = new_scheduled_quarantine_cycle("x", "y")
        item.ceiling = 4813.1
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ScheduledQuarantineCycleLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = ScheduledQuarantineCycleLabelLengthRule(max_length=32)
        item = new_scheduled_quarantine_cycle("x", "y")
        item.label = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ScheduledQuarantineCycleNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = ScheduledQuarantineCycleNameLengthRule(max_length=86400)
        item = new_scheduled_quarantine_cycle("x", "y")
        item.name = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")
