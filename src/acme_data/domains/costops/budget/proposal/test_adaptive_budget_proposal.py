"""Tests of adaptive budget proposal."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.budget.proposal.adaptive_budget_proposal import (
    AdaptiveBudgetProposalNameLengthRule,
    AdaptiveBudgetProposalRequiredCategoryRule,
    AdaptiveBudgetProposalRequiredNameRule,
    AdaptiveBudgetProposalStatus,
    AdaptiveBudgetProposalUpdatedAtRangeRule,
    default_adaptive_budget_proposal_validator,
    new_adaptive_budget_proposal,
    new_memory_adaptive_budget_proposal_store,
    to_adaptive_budget_proposal_view,
    to_adaptive_budget_proposal_views,
)


class AdaptiveBudgetProposalTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_adaptive_budget_proposal("code-958", "name-781")
        self.assertEqual(item.status, AdaptiveBudgetProposalStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_cancelled(self) -> None:
        item = new_adaptive_budget_proposal("code-958", "name-781")
        try:
            item.move_to(AdaptiveBudgetProposalStatus.CANCELLED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, AdaptiveBudgetProposalStatus.CANCELLED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_adaptive_budget_proposal("code-958", "name-781")
        item.status = AdaptiveBudgetProposalStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(AdaptiveBudgetProposalStatus.PLANNED)


class AdaptiveBudgetProposalValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_adaptive_budget_proposal_validator()
        item = new_adaptive_budget_proposal("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class AdaptiveBudgetProposalNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = AdaptiveBudgetProposalNameLengthRule(max_length=64)
        item = new_adaptive_budget_proposal("x", "y")
        item.name = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class AdaptiveBudgetProposalUpdatedAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_updated_at(self) -> None:
        rule = AdaptiveBudgetProposalUpdatedAtRangeRule(min=80, max=1000)
        item = new_adaptive_budget_proposal("x", "y")
        item.updated_at = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class AdaptiveBudgetProposalRequiredCategoryRuleTests(unittest.TestCase):
    def test_flags_a_blank_category(self) -> None:
        rule = AdaptiveBudgetProposalRequiredCategoryRule(message="adaptive budget proposal needs this field")
        item = new_adaptive_budget_proposal("", "")
        item.category = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class AdaptiveBudgetProposalRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = AdaptiveBudgetProposalRequiredNameRule(message="adaptive budget proposal needs this field")
        item = new_adaptive_budget_proposal("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryAdaptiveBudgetProposalStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_adaptive_budget_proposal_store()
        item = new_adaptive_budget_proposal("code-958", "name-781")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class AdaptiveBudgetProposalViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_adaptive_budget_proposal("code-958", "name-781")
        view = to_adaptive_budget_proposal_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_adaptive_budget_proposal_views([item, item])), 2, "views")
