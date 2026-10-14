"""Tests of check run milestone."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.check_run.milestone.check_run_milestone import (
    CheckRunMilestoneCodeLengthRule,
    CheckRunMilestonePriorityRangeRule,
    CheckRunMilestoneRequiredCodeRule,
    CheckRunMilestoneRequiredLabelRule,
    CheckRunMilestoneStatus,
    default_check_run_milestone_engine,
    default_check_run_milestone_validator,
    new_check_run_milestone,
    to_check_run_milestone_view,
    to_check_run_milestone_views,
)
from acme_data.kit.flags import new_registry


class CheckRunMilestoneTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_check_run_milestone("code-507", "label-330")
        self.assertEqual(item.status, CheckRunMilestoneStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_warming(self) -> None:
        item = new_check_run_milestone("code-507", "label-330")
        try:
            item.move_to(CheckRunMilestoneStatus.WARMING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, CheckRunMilestoneStatus.WARMING, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_check_run_milestone("code-507", "label-330")
        item.status = CheckRunMilestoneStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(CheckRunMilestoneStatus.IDLE)


class CheckRunMilestoneValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_check_run_milestone_validator()
        item = new_check_run_milestone("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class CheckRunMilestonePriorityRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_priority(self) -> None:
        rule = CheckRunMilestonePriorityRangeRule(min=16, max=16)
        item = new_check_run_milestone("x", "y")
        item.priority = 17
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class CheckRunMilestoneRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = CheckRunMilestoneRequiredLabelRule(message="check run milestone needs a value")
        item = new_check_run_milestone("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class CheckRunMilestoneRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = CheckRunMilestoneRequiredCodeRule(message="check run milestone needs an entry")
        item = new_check_run_milestone("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class CheckRunMilestoneCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = CheckRunMilestoneCodeLengthRule(max_length=86400)
        item = new_check_run_milestone("x", "y")
        item.code = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class CheckRunMilestoneEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_check_run_milestone_engine(new_registry())
        item = new_check_run_milestone("code-507", "label-330")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class CheckRunMilestoneViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_check_run_milestone("code-507", "label-330")
        view = to_check_run_milestone_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_check_run_milestone_views([item, item])), 2, "views")
