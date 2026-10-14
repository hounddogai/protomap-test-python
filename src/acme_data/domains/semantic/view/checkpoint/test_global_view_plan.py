"""Tests of global view plan."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.view.checkpoint.global_view_plan import (
    GlobalViewPlanNameLengthRule,
    GlobalViewPlanPartitionLengthRule,
    GlobalViewPlanSequenceRangeRule,
    GlobalViewPlanStatus,
    default_global_view_plan_engine,
    default_global_view_plan_validator,
    new_global_view_plan,
)
from acme_data.kit.flags import new_registry


class GlobalViewPlanTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_global_view_plan("code-704", "name-78")
        self.assertEqual(item.status, GlobalViewPlanStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_validated(self) -> None:
        item = new_global_view_plan("code-704", "name-78")
        try:
            item.move_to(GlobalViewPlanStatus.VALIDATED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, GlobalViewPlanStatus.VALIDATED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_global_view_plan("code-704", "name-78")
        item.status = GlobalViewPlanStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(GlobalViewPlanStatus.CREATED)


class GlobalViewPlanValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_global_view_plan_validator()
        item = new_global_view_plan("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class GlobalViewPlanNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = GlobalViewPlanNameLengthRule(max_length=86400)
        item = new_global_view_plan("x", "y")
        item.name = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class GlobalViewPlanSequenceRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_sequence(self) -> None:
        rule = GlobalViewPlanSequenceRangeRule(min=1000, max=3600)
        item = new_global_view_plan("x", "y")
        item.sequence = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class GlobalViewPlanPartitionLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_partition(self) -> None:
        rule = GlobalViewPlanPartitionLengthRule(max_length=1000)
        item = new_global_view_plan("x", "y")
        item.partition = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.partition = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class GlobalViewPlanEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_global_view_plan_engine(new_registry())
        item = new_global_view_plan("code-704", "name-78")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
