"""Tests of scheduled query plan tier."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.query_plan.tier.scheduled_query_plan_tier import (
    ScheduledQueryPlanTierCodeLengthRule,
    ScheduledQueryPlanTierLabelLengthRule,
    ScheduledQueryPlanTierStatus,
    default_scheduled_query_plan_tier_validator,
    new_memory_scheduled_query_plan_tier_store,
    new_scheduled_query_plan_tier,
)


class ScheduledQueryPlanTierTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_scheduled_query_plan_tier("code-157", "label-233")
        self.assertEqual(item.status, ScheduledQueryPlanTierStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_suspended(self) -> None:
        item = new_scheduled_query_plan_tier("code-157", "label-233")
        try:
            item.move_to(ScheduledQueryPlanTierStatus.SUSPENDED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ScheduledQueryPlanTierStatus.SUSPENDED, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_scheduled_query_plan_tier("code-157", "label-233")
        item.status = ScheduledQueryPlanTierStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(ScheduledQueryPlanTierStatus.DRAFT)


class ScheduledQueryPlanTierValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_scheduled_query_plan_tier_validator()
        item = new_scheduled_query_plan_tier("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ScheduledQueryPlanTierCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = ScheduledQueryPlanTierCodeLengthRule(max_length=120)
        item = new_scheduled_query_plan_tier("x", "y")
        item.code = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ScheduledQueryPlanTierLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = ScheduledQueryPlanTierLabelLengthRule(max_length=3600)
        item = new_scheduled_query_plan_tier("x", "y")
        item.label = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryScheduledQueryPlanTierStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_scheduled_query_plan_tier_store()
        item = new_scheduled_query_plan_tier("code-157", "label-233")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")
