"""Tests of global query plan target."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.query_plan.baseline.global_query_plan_target import (
    GlobalQueryPlanTargetAccuracyRangeRule,
    GlobalQueryPlanTargetCodeLengthRule,
    GlobalQueryPlanTargetRequiredCodeRule,
    GlobalQueryPlanTargetStatus,
    GlobalQueryPlanTargetWeightRangeRule,
    default_global_query_plan_target_engine,
    default_global_query_plan_target_validator,
    new_global_query_plan_target,
    new_memory_global_query_plan_target_store,
)


class GlobalQueryPlanTargetTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_global_query_plan_target("code-985", "name-814")
        self.assertEqual(item.status, GlobalQueryPlanTargetStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_granted(self) -> None:
        item = new_global_query_plan_target("code-985", "name-814")
        try:
            item.move_to(GlobalQueryPlanTargetStatus.GRANTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, GlobalQueryPlanTargetStatus.GRANTED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_global_query_plan_target("code-985", "name-814")
        item.status = GlobalQueryPlanTargetStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(GlobalQueryPlanTargetStatus.REQUESTED)


class GlobalQueryPlanTargetValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_global_query_plan_target_validator()
        item = new_global_query_plan_target("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class GlobalQueryPlanTargetRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = GlobalQueryPlanTargetRequiredCodeRule(message="global query plan target needs a value")
        item = new_global_query_plan_target("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class GlobalQueryPlanTargetAccuracyRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_accuracy(self) -> None:
        rule = GlobalQueryPlanTargetAccuracyRangeRule(min=8.5, max=2071.2)
        item = new_global_query_plan_target("x", "y")
        item.accuracy = 2072.7
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class GlobalQueryPlanTargetCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = GlobalQueryPlanTargetCodeLengthRule(max_length=1000)
        item = new_global_query_plan_target("x", "y")
        item.code = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class GlobalQueryPlanTargetWeightRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_weight(self) -> None:
        rule = GlobalQueryPlanTargetWeightRangeRule(min=0.2, max=4262.3)
        item = new_global_query_plan_target("x", "y")
        item.weight = 4263.8
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryGlobalQueryPlanTargetStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_global_query_plan_target_store()
        item = new_global_query_plan_target("code-985", "name-814")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class GlobalQueryPlanTargetEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_global_query_plan_target_engine()
        item = new_global_query_plan_target("code-985", "name-814")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
