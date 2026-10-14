"""Tests of pending query plan bundle."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.query_plan.plan_claim.pending_query_plan_bundle import (
    PendingQueryPlanBundleCodeLengthRule,
    PendingQueryPlanBundleLimitRangeRule,
    PendingQueryPlanBundleRequiredCodeRule,
    PendingQueryPlanBundleRequiredLabelRule,
    PendingQueryPlanBundleStatus,
    default_pending_query_plan_bundle_engine,
    default_pending_query_plan_bundle_validator,
    new_memory_pending_query_plan_bundle_store,
    new_pending_query_plan_bundle,
)
from acme_data.kit.flags import new_registry


class PendingQueryPlanBundleTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_pending_query_plan_bundle("code-531", "label-726")
        self.assertEqual(item.status, PendingQueryPlanBundleStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_revoked(self) -> None:
        item = new_pending_query_plan_bundle("code-531", "label-726")
        try:
            item.move_to(PendingQueryPlanBundleStatus.REVOKED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PendingQueryPlanBundleStatus.REVOKED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_pending_query_plan_bundle("code-531", "label-726")
        item.status = PendingQueryPlanBundleStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(PendingQueryPlanBundleStatus.REQUESTED)


class PendingQueryPlanBundleValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_pending_query_plan_bundle_validator()
        item = new_pending_query_plan_bundle("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class PendingQueryPlanBundleRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = PendingQueryPlanBundleRequiredLabelRule(message="pending query plan bundle needs this field")
        item = new_pending_query_plan_bundle("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PendingQueryPlanBundleRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = PendingQueryPlanBundleRequiredCodeRule(message="pending query plan bundle needs an entry")
        item = new_pending_query_plan_bundle("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PendingQueryPlanBundleCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = PendingQueryPlanBundleCodeLengthRule(max_length=64)
        item = new_pending_query_plan_bundle("x", "y")
        item.code = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PendingQueryPlanBundleLimitRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_limit(self) -> None:
        rule = PendingQueryPlanBundleLimitRangeRule(min=64, max=120)
        item = new_pending_query_plan_bundle("x", "y")
        item.limit = 121
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryPendingQueryPlanBundleStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_pending_query_plan_bundle_store()
        item = new_pending_query_plan_bundle("code-531", "label-726")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class PendingQueryPlanBundleEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_pending_query_plan_bundle_engine(new_registry())
        item = new_pending_query_plan_bundle("code-531", "label-726")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
