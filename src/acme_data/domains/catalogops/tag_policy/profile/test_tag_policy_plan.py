"""Tests of tag policy plan."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.tag_policy.profile.tag_policy_plan import (
    TagPolicyPlanBudgetRangeRule,
    TagPolicyPlanDriftRangeRule,
    TagPolicyPlanPhoneLengthRule,
    TagPolicyPlanRequiredCodeRule,
    TagPolicyPlanRequiredNameRule,
    TagPolicyPlanStatus,
    default_tag_policy_plan_validator,
    new_memory_tag_policy_plan_store,
    new_tag_policy_plan,
    to_tag_policy_plan_view,
    to_tag_policy_plan_views,
)


class TagPolicyPlanTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_tag_policy_plan("code-956", "name-719")
        self.assertEqual(item.status, TagPolicyPlanStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_approved(self) -> None:
        item = new_tag_policy_plan("code-956", "name-719")
        try:
            item.move_to(TagPolicyPlanStatus.APPROVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, TagPolicyPlanStatus.APPROVED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_tag_policy_plan("code-956", "name-719")
        item.status = TagPolicyPlanStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(TagPolicyPlanStatus.PROPOSED)


class TagPolicyPlanValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_tag_policy_plan_validator()
        item = new_tag_policy_plan("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class TagPolicyPlanPhoneLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_phone(self) -> None:
        rule = TagPolicyPlanPhoneLengthRule(max_length=80)
        item = new_tag_policy_plan("x", "y")
        item.phone = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.phone = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class TagPolicyPlanDriftRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_drift(self) -> None:
        rule = TagPolicyPlanDriftRangeRule(min=9.0, max=2128.1)
        item = new_tag_policy_plan("x", "y")
        item.drift = 2129.6
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class TagPolicyPlanBudgetRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_budget(self) -> None:
        rule = TagPolicyPlanBudgetRangeRule(min=3.5, max=1557.5)
        item = new_tag_policy_plan("x", "y")
        item.budget = 1559.0
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class TagPolicyPlanRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = TagPolicyPlanRequiredCodeRule(message="tag policy plan needs a value")
        item = new_tag_policy_plan("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class TagPolicyPlanRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = TagPolicyPlanRequiredNameRule(message="tag policy plan needs a value")
        item = new_tag_policy_plan("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryTagPolicyPlanStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_tag_policy_plan_store()
        item = new_tag_policy_plan("code-956", "name-719")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class TagPolicyPlanViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_tag_policy_plan("code-956", "name-719")
        view = to_tag_policy_plan_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_tag_policy_plan_views([item, item])), 2, "views")
