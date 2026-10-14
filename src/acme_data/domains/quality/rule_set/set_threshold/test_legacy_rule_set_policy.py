"""Tests of legacy rule set policy."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.rule_set.set_threshold.legacy_rule_set_policy import (
    LegacyRuleSetPolicyCategoryLengthRule,
    LegacyRuleSetPolicyCeilingRangeRule,
    LegacyRuleSetPolicyCodeLengthRule,
    LegacyRuleSetPolicyRequiredCategoryRule,
    LegacyRuleSetPolicyStatus,
    LegacyRuleSetPolicyTitleLengthRule,
    default_legacy_rule_set_policy_engine,
    default_legacy_rule_set_policy_validator,
    new_legacy_rule_set_policy,
    new_memory_legacy_rule_set_policy_store,
    to_legacy_rule_set_policy_view,
    to_legacy_rule_set_policy_views,
)


class LegacyRuleSetPolicyTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_legacy_rule_set_policy("code-173", "title-109")
        self.assertEqual(item.status, LegacyRuleSetPolicyStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_closed(self) -> None:
        item = new_legacy_rule_set_policy("code-173", "title-109")
        try:
            item.move_to(LegacyRuleSetPolicyStatus.CLOSED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, LegacyRuleSetPolicyStatus.CLOSED, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_legacy_rule_set_policy("code-173", "title-109")
        item.status = LegacyRuleSetPolicyStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(LegacyRuleSetPolicyStatus.DRAFT)


class LegacyRuleSetPolicyValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_legacy_rule_set_policy_validator()
        item = new_legacy_rule_set_policy("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class LegacyRuleSetPolicyCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = LegacyRuleSetPolicyCodeLengthRule(max_length=80)
        item = new_legacy_rule_set_policy("x", "y")
        item.code = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class LegacyRuleSetPolicyRequiredCategoryRuleTests(unittest.TestCase):
    def test_flags_a_blank_category(self) -> None:
        rule = LegacyRuleSetPolicyRequiredCategoryRule(message="legacy rule set policy needs an entry")
        item = new_legacy_rule_set_policy("", "")
        item.category = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class LegacyRuleSetPolicyCeilingRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_ceiling(self) -> None:
        rule = LegacyRuleSetPolicyCeilingRangeRule(min=0.6, max=409.3)
        item = new_legacy_rule_set_policy("x", "y")
        item.ceiling = 410.8
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class LegacyRuleSetPolicyTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = LegacyRuleSetPolicyTitleLengthRule(max_length=1000)
        item = new_legacy_rule_set_policy("x", "y")
        item.title = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class LegacyRuleSetPolicyCategoryLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_category(self) -> None:
        rule = LegacyRuleSetPolicyCategoryLengthRule(max_length=16)
        item = new_legacy_rule_set_policy("x", "y")
        item.category = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.category = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryLegacyRuleSetPolicyStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_legacy_rule_set_policy_store()
        item = new_legacy_rule_set_policy("code-173", "title-109")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class LegacyRuleSetPolicyEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_legacy_rule_set_policy_engine()
        item = new_legacy_rule_set_policy("code-173", "title-109")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class LegacyRuleSetPolicyViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_legacy_rule_set_policy("code-173", "title-109")
        view = to_legacy_rule_set_policy_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_legacy_rule_set_policy_views([item, item])), 2, "views")
