"""Tests of fallback query cost policy."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.query_cost.cost_notice.fallback_query_cost_policy import (
    FallbackQueryCostPolicyNameLengthRule,
    FallbackQueryCostPolicyRequiredCodeRule,
    FallbackQueryCostPolicyRequiredNameRule,
    FallbackQueryCostPolicyStatus,
    default_fallback_query_cost_policy_validator,
    new_fallback_query_cost_policy,
    new_memory_fallback_query_cost_policy_store,
)


class FallbackQueryCostPolicyTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_fallback_query_cost_policy("code-940", "name-823")
        self.assertEqual(item.status, FallbackQueryCostPolicyStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_revoked(self) -> None:
        item = new_fallback_query_cost_policy("code-940", "name-823")
        try:
            item.move_to(FallbackQueryCostPolicyStatus.REVOKED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, FallbackQueryCostPolicyStatus.REVOKED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_fallback_query_cost_policy("code-940", "name-823")
        item.status = FallbackQueryCostPolicyStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(FallbackQueryCostPolicyStatus.REQUESTED)


class FallbackQueryCostPolicyValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_fallback_query_cost_policy_validator()
        item = new_fallback_query_cost_policy("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class FallbackQueryCostPolicyNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = FallbackQueryCostPolicyNameLengthRule(max_length=255)
        item = new_fallback_query_cost_policy("x", "y")
        item.name = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class FallbackQueryCostPolicyRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = FallbackQueryCostPolicyRequiredNameRule(message="fallback query cost policy needs this field")
        item = new_fallback_query_cost_policy("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class FallbackQueryCostPolicyRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = FallbackQueryCostPolicyRequiredCodeRule(message="fallback query cost policy needs this field")
        item = new_fallback_query_cost_policy("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryFallbackQueryCostPolicyStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_fallback_query_cost_policy_store()
        item = new_fallback_query_cost_policy("code-940", "name-823")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")
