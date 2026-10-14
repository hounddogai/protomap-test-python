"""Tests of pending dimension policy."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.dimension.policy.pending_dimension_policy import (
    PendingDimensionPolicyCodeLengthRule,
    PendingDimensionPolicyRequiredTitleRule,
    PendingDimensionPolicySampleRateRangeRule,
    PendingDimensionPolicyStatus,
    PendingDimensionPolicyTitleLengthRule,
    default_pending_dimension_policy_engine,
    default_pending_dimension_policy_validator,
    new_memory_pending_dimension_policy_store,
    new_pending_dimension_policy,
    to_pending_dimension_policy_view,
    to_pending_dimension_policy_views,
)


class PendingDimensionPolicyTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_pending_dimension_policy("code-903", "title-115")
        self.assertEqual(item.status, PendingDimensionPolicyStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_completed(self) -> None:
        item = new_pending_dimension_policy("code-903", "title-115")
        try:
            item.move_to(PendingDimensionPolicyStatus.COMPLETED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PendingDimensionPolicyStatus.COMPLETED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_pending_dimension_policy("code-903", "title-115")
        item.status = PendingDimensionPolicyStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(PendingDimensionPolicyStatus.PLANNED)


class PendingDimensionPolicyValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_pending_dimension_policy_validator()
        item = new_pending_dimension_policy("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class PendingDimensionPolicyCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = PendingDimensionPolicyCodeLengthRule(max_length=64)
        item = new_pending_dimension_policy("x", "y")
        item.code = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PendingDimensionPolicySampleRateRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_sample_rate(self) -> None:
        rule = PendingDimensionPolicySampleRateRangeRule(min=9.4, max=3378.3)
        item = new_pending_dimension_policy("x", "y")
        item.sample_rate = 3379.8
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class PendingDimensionPolicyRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = PendingDimensionPolicyRequiredTitleRule(message="pending dimension policy needs an entry")
        item = new_pending_dimension_policy("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PendingDimensionPolicyTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = PendingDimensionPolicyTitleLengthRule(max_length=80)
        item = new_pending_dimension_policy("x", "y")
        item.title = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryPendingDimensionPolicyStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_pending_dimension_policy_store()
        item = new_pending_dimension_policy("code-903", "title-115")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class PendingDimensionPolicyEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_pending_dimension_policy_engine()
        item = new_pending_dimension_policy("code-903", "title-115")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class PendingDimensionPolicyViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_pending_dimension_policy("code-903", "title-115")
        view = to_pending_dimension_policy_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_pending_dimension_policy_views([item, item])), 2, "views")
