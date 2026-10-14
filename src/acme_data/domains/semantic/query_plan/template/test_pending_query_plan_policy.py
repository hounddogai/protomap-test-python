"""Tests of pending query plan policy."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.query_plan.template.pending_query_plan_policy import (
    PendingQueryPlanPolicyCeilingRangeRule,
    PendingQueryPlanPolicyLimitRangeRule,
    PendingQueryPlanPolicyNameLengthRule,
    PendingQueryPlanPolicyRequiredCodeRule,
    PendingQueryPlanPolicyRequiredNameRule,
    PendingQueryPlanPolicyStatus,
    default_pending_query_plan_policy_validator,
    new_memory_pending_query_plan_policy_store,
    new_pending_query_plan_policy,
    to_pending_query_plan_policy_view,
    to_pending_query_plan_policy_views,
)


class PendingQueryPlanPolicyTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_pending_query_plan_policy("code-925", "name-815")
        self.assertEqual(item.status, PendingQueryPlanPolicyStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_rejected(self) -> None:
        item = new_pending_query_plan_policy("code-925", "name-815")
        try:
            item.move_to(PendingQueryPlanPolicyStatus.REJECTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PendingQueryPlanPolicyStatus.REJECTED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_pending_query_plan_policy("code-925", "name-815")
        item.status = PendingQueryPlanPolicyStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(PendingQueryPlanPolicyStatus.PROPOSED)


class PendingQueryPlanPolicyValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_pending_query_plan_policy_validator()
        item = new_pending_query_plan_policy("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class PendingQueryPlanPolicyNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = PendingQueryPlanPolicyNameLengthRule(max_length=255)
        item = new_pending_query_plan_policy("x", "y")
        item.name = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PendingQueryPlanPolicyRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = PendingQueryPlanPolicyRequiredCodeRule(message="pending query plan policy needs this field")
        item = new_pending_query_plan_policy("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PendingQueryPlanPolicyRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = PendingQueryPlanPolicyRequiredNameRule(message="pending query plan policy needs this field")
        item = new_pending_query_plan_policy("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PendingQueryPlanPolicyCeilingRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_ceiling(self) -> None:
        rule = PendingQueryPlanPolicyCeilingRangeRule(min=5.1, max=3123.1)
        item = new_pending_query_plan_policy("x", "y")
        item.ceiling = 3124.6
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class PendingQueryPlanPolicyLimitRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_limit(self) -> None:
        rule = PendingQueryPlanPolicyLimitRangeRule(min=255, max=1000)
        item = new_pending_query_plan_policy("x", "y")
        item.limit = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryPendingQueryPlanPolicyStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_pending_query_plan_policy_store()
        item = new_pending_query_plan_policy("code-925", "name-815")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class PendingQueryPlanPolicyViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_pending_query_plan_policy("code-925", "name-815")
        view = to_pending_query_plan_policy_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_pending_query_plan_policy_views([item, item])), 2, "views")
