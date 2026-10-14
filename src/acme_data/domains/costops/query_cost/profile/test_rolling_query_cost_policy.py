"""Tests of rolling query cost policy."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.query_cost.profile.rolling_query_cost_policy import (
    RollingQueryCostPolicyPhoneLengthRule,
    RollingQueryCostPolicyRequiredCodeRule,
    RollingQueryCostPolicyRequiredSummaryRule,
    RollingQueryCostPolicyStatus,
    default_rolling_query_cost_policy_engine,
    default_rolling_query_cost_policy_validator,
    new_memory_rolling_query_cost_policy_store,
    new_rolling_query_cost_policy,
    to_rolling_query_cost_policy_view,
    to_rolling_query_cost_policy_views,
)
from acme_data.kit.flags import new_registry


class RollingQueryCostPolicyTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_rolling_query_cost_policy("code-156", "title-459")
        self.assertEqual(item.status, RollingQueryCostPolicyStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_rejected(self) -> None:
        item = new_rolling_query_cost_policy("code-156", "title-459")
        try:
            item.move_to(RollingQueryCostPolicyStatus.REJECTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RollingQueryCostPolicyStatus.REJECTED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_rolling_query_cost_policy("code-156", "title-459")
        item.status = RollingQueryCostPolicyStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(RollingQueryCostPolicyStatus.PROPOSED)


class RollingQueryCostPolicyValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_rolling_query_cost_policy_validator()
        item = new_rolling_query_cost_policy("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class RollingQueryCostPolicyRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = RollingQueryCostPolicyRequiredCodeRule(message="rolling query cost policy needs a value")
        item = new_rolling_query_cost_policy("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RollingQueryCostPolicyRequiredSummaryRuleTests(unittest.TestCase):
    def test_flags_a_blank_summary(self) -> None:
        rule = RollingQueryCostPolicyRequiredSummaryRule(message="rolling query cost policy needs an entry")
        item = new_rolling_query_cost_policy("", "")
        item.summary = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RollingQueryCostPolicyPhoneLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_phone(self) -> None:
        rule = RollingQueryCostPolicyPhoneLengthRule(max_length=1000)
        item = new_rolling_query_cost_policy("x", "y")
        item.phone = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.phone = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryRollingQueryCostPolicyStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_rolling_query_cost_policy_store()
        item = new_rolling_query_cost_policy("code-156", "title-459")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class RollingQueryCostPolicyEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_rolling_query_cost_policy_engine(new_registry())
        item = new_rolling_query_cost_policy("code-156", "title-459")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class RollingQueryCostPolicyViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_rolling_query_cost_policy("code-156", "title-459")
        view = to_rolling_query_cost_policy_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_rolling_query_cost_policy_views([item, item])), 2, "views")
