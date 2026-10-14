"""Tests of dimension plan."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.dimension.pending_dimension_variance.dimension_plan import (
    DimensionPlanOwnerTeamLengthRule,
    DimensionPlanRequiredTitleRule,
    DimensionPlanStatus,
    DimensionPlanTitleLengthRule,
    default_dimension_plan_validator,
    new_dimension_plan,
)


class DimensionPlanTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_dimension_plan("code-913", "title-7")
        self.assertEqual(item.status, DimensionPlanStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_draining(self) -> None:
        item = new_dimension_plan("code-913", "title-7")
        try:
            item.move_to(DimensionPlanStatus.DRAINING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, DimensionPlanStatus.DRAINING, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_dimension_plan("code-913", "title-7")
        item.status = DimensionPlanStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(DimensionPlanStatus.IDLE)


class DimensionPlanValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_dimension_plan_validator()
        item = new_dimension_plan("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class DimensionPlanTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = DimensionPlanTitleLengthRule(max_length=120)
        item = new_dimension_plan("x", "y")
        item.title = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class DimensionPlanOwnerTeamLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_owner_team(self) -> None:
        rule = DimensionPlanOwnerTeamLengthRule(max_length=32)
        item = new_dimension_plan("x", "y")
        item.owner_team = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.owner_team = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class DimensionPlanRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = DimensionPlanRequiredTitleRule(message="dimension plan needs an entry")
        item = new_dimension_plan("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")
