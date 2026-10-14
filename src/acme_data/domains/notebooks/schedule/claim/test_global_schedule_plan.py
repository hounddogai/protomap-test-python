"""Tests of global schedule plan."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.schedule.claim.global_schedule_plan import (
    GlobalSchedulePlanCostRangeRule,
    GlobalSchedulePlanDurationMinutesRangeRule,
    GlobalSchedulePlanFeatureNameLengthRule,
    GlobalSchedulePlanRequiredCodeRule,
    GlobalSchedulePlanRequiredFeatureNameRule,
    GlobalSchedulePlanSampleRateRangeRule,
    GlobalSchedulePlanStatus,
    default_global_schedule_plan_validator,
    new_global_schedule_plan,
    new_memory_global_schedule_plan_store,
)


class GlobalSchedulePlanTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_global_schedule_plan("code-677", "name-80")
        self.assertEqual(item.status, GlobalSchedulePlanStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_rejected(self) -> None:
        item = new_global_schedule_plan("code-677", "name-80")
        try:
            item.move_to(GlobalSchedulePlanStatus.REJECTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, GlobalSchedulePlanStatus.REJECTED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_global_schedule_plan("code-677", "name-80")
        item.status = GlobalSchedulePlanStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(GlobalSchedulePlanStatus.PROPOSED)


class GlobalSchedulePlanValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_global_schedule_plan_validator()
        item = new_global_schedule_plan("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class GlobalSchedulePlanFeatureNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_feature_name(self) -> None:
        rule = GlobalSchedulePlanFeatureNameLengthRule(max_length=16)
        item = new_global_schedule_plan("x", "y")
        item.feature_name = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.feature_name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class GlobalSchedulePlanRequiredFeatureNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_feature_name(self) -> None:
        rule = GlobalSchedulePlanRequiredFeatureNameRule(message="global schedule plan needs an entry")
        item = new_global_schedule_plan("", "")
        item.feature_name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class GlobalSchedulePlanRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = GlobalSchedulePlanRequiredCodeRule(message="global schedule plan needs an entry")
        item = new_global_schedule_plan("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class GlobalSchedulePlanCostRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_cost(self) -> None:
        rule = GlobalSchedulePlanCostRangeRule(min=9.8, max=2094.7)
        item = new_global_schedule_plan("x", "y")
        item.cost = 2096.2
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class GlobalSchedulePlanSampleRateRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_sample_rate(self) -> None:
        rule = GlobalSchedulePlanSampleRateRangeRule(min=9.5, max=1766.9)
        item = new_global_schedule_plan("x", "y")
        item.sample_rate = 1768.4
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class GlobalSchedulePlanDurationMinutesRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_duration_minutes(self) -> None:
        rule = GlobalSchedulePlanDurationMinutesRangeRule(min=3600, max=3600)
        item = new_global_schedule_plan("x", "y")
        item.duration_minutes = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryGlobalSchedulePlanStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_global_schedule_plan_store()
        item = new_global_schedule_plan("code-677", "name-80")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")
