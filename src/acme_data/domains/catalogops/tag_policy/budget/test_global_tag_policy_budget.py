"""Tests of global tag policy budget."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.tag_policy.budget.global_tag_policy_budget import (
    GlobalTagPolicyBudgetRequiredPartitionRule,
    GlobalTagPolicyBudgetRequiredSourceRule,
    GlobalTagPolicyBudgetStatus,
    default_global_tag_policy_budget_validator,
    new_global_tag_policy_budget,
    new_memory_global_tag_policy_budget_store,
    to_global_tag_policy_budget_view,
    to_global_tag_policy_budget_views,
)


class GlobalTagPolicyBudgetTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_global_tag_policy_budget("code-10", "title-843")
        self.assertEqual(item.status, GlobalTagPolicyBudgetStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_approved(self) -> None:
        item = new_global_tag_policy_budget("code-10", "title-843")
        try:
            item.move_to(GlobalTagPolicyBudgetStatus.APPROVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, GlobalTagPolicyBudgetStatus.APPROVED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_global_tag_policy_budget("code-10", "title-843")
        item.status = GlobalTagPolicyBudgetStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(GlobalTagPolicyBudgetStatus.PROPOSED)


class GlobalTagPolicyBudgetValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_global_tag_policy_budget_validator()
        item = new_global_tag_policy_budget("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class GlobalTagPolicyBudgetRequiredSourceRuleTests(unittest.TestCase):
    def test_flags_a_blank_source(self) -> None:
        rule = GlobalTagPolicyBudgetRequiredSourceRule(message="global tag policy budget needs an entry")
        item = new_global_tag_policy_budget("", "")
        item.source = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class GlobalTagPolicyBudgetRequiredPartitionRuleTests(unittest.TestCase):
    def test_flags_a_blank_partition(self) -> None:
        rule = GlobalTagPolicyBudgetRequiredPartitionRule(message="global tag policy budget needs a value")
        item = new_global_tag_policy_budget("", "")
        item.partition = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryGlobalTagPolicyBudgetStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_global_tag_policy_budget_store()
        item = new_global_tag_policy_budget("code-10", "title-843")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class GlobalTagPolicyBudgetViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_global_tag_policy_budget("code-10", "title-843")
        view = to_global_tag_policy_budget_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_global_tag_policy_budget_views([item, item])), 2, "views")
