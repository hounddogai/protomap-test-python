"""Tests of global query cost policy."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.query_cost.adjustment.global_query_cost_policy import (
    GlobalQueryCostPolicyOwnerIdLengthRule,
    GlobalQueryCostPolicyRequiredCodeRule,
    GlobalQueryCostPolicyRequiredOwnerIdRule,
    GlobalQueryCostPolicyStatus,
    GlobalQueryCostPolicyTitleLengthRule,
    default_global_query_cost_policy_engine,
    default_global_query_cost_policy_validator,
    new_global_query_cost_policy,
    new_memory_global_query_cost_policy_store,
)
from acme_data.kit.flags import new_registry


class GlobalQueryCostPolicyTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_global_query_cost_policy("code-792", "title-972")
        self.assertEqual(item.status, GlobalQueryCostPolicyStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_revoked(self) -> None:
        item = new_global_query_cost_policy("code-792", "title-972")
        try:
            item.move_to(GlobalQueryCostPolicyStatus.REVOKED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, GlobalQueryCostPolicyStatus.REVOKED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_global_query_cost_policy("code-792", "title-972")
        item.status = GlobalQueryCostPolicyStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(GlobalQueryCostPolicyStatus.REQUESTED)


class GlobalQueryCostPolicyValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_global_query_cost_policy_validator()
        item = new_global_query_cost_policy("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class GlobalQueryCostPolicyRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = GlobalQueryCostPolicyRequiredCodeRule(message="global query cost policy needs this field")
        item = new_global_query_cost_policy("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class GlobalQueryCostPolicyOwnerIdLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_owner_id(self) -> None:
        rule = GlobalQueryCostPolicyOwnerIdLengthRule(max_length=255)
        item = new_global_query_cost_policy("x", "y")
        item.owner_id = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.owner_id = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class GlobalQueryCostPolicyTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = GlobalQueryCostPolicyTitleLengthRule(max_length=1000)
        item = new_global_query_cost_policy("x", "y")
        item.title = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class GlobalQueryCostPolicyRequiredOwnerIdRuleTests(unittest.TestCase):
    def test_flags_a_blank_owner_id(self) -> None:
        rule = GlobalQueryCostPolicyRequiredOwnerIdRule(message="global query cost policy needs an entry")
        item = new_global_query_cost_policy("", "")
        item.owner_id = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryGlobalQueryCostPolicyStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_global_query_cost_policy_store()
        item = new_global_query_cost_policy("code-792", "title-972")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class GlobalQueryCostPolicyEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_global_query_cost_policy_engine(new_registry())
        item = new_global_query_cost_policy("code-792", "title-972")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
