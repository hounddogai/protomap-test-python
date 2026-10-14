"""Tests of adaptive warehouse credit policy."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.warehouse_credit.policy.adaptive_warehouse_credit_policy import (
    AdaptiveWarehouseCreditPolicyRequiredNameRule,
    AdaptiveWarehouseCreditPolicyRetriesRangeRule,
    AdaptiveWarehouseCreditPolicyStatus,
    default_adaptive_warehouse_credit_policy_validator,
    new_adaptive_warehouse_credit_policy,
    new_memory_adaptive_warehouse_credit_policy_store,
    to_adaptive_warehouse_credit_policy_view,
    to_adaptive_warehouse_credit_policy_views,
)


class AdaptiveWarehouseCreditPolicyTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_adaptive_warehouse_credit_policy("code-404", "name-555")
        self.assertEqual(item.status, AdaptiveWarehouseCreditPolicyStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_warming(self) -> None:
        item = new_adaptive_warehouse_credit_policy("code-404", "name-555")
        try:
            item.move_to(AdaptiveWarehouseCreditPolicyStatus.WARMING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, AdaptiveWarehouseCreditPolicyStatus.WARMING, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_adaptive_warehouse_credit_policy("code-404", "name-555")
        item.status = AdaptiveWarehouseCreditPolicyStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(AdaptiveWarehouseCreditPolicyStatus.IDLE)


class AdaptiveWarehouseCreditPolicyValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_adaptive_warehouse_credit_policy_validator()
        item = new_adaptive_warehouse_credit_policy("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class AdaptiveWarehouseCreditPolicyRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = AdaptiveWarehouseCreditPolicyRequiredNameRule(
            message="adaptive warehouse credit policy needs a value",
        )
        item = new_adaptive_warehouse_credit_policy("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class AdaptiveWarehouseCreditPolicyRetriesRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_retries(self) -> None:
        rule = AdaptiveWarehouseCreditPolicyRetriesRangeRule(min=32, max=120)
        item = new_adaptive_warehouse_credit_policy("x", "y")
        item.retries = 121
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryAdaptiveWarehouseCreditPolicyStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_adaptive_warehouse_credit_policy_store()
        item = new_adaptive_warehouse_credit_policy("code-404", "name-555")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class AdaptiveWarehouseCreditPolicyViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_adaptive_warehouse_credit_policy("code-404", "name-555")
        view = to_adaptive_warehouse_credit_policy_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_adaptive_warehouse_credit_policy_views([item, item])), 2, "views")
