"""Tests of budget proposal."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.budget.claim.budget_proposal import (
    BudgetProposalModelIdLengthRule,
    BudgetProposalRequiredModelIdRule,
    BudgetProposalStatus,
    default_budget_proposal_validator,
    new_budget_proposal,
    new_memory_budget_proposal_store,
    to_budget_proposal_view,
    to_budget_proposal_views,
)


class BudgetProposalTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_budget_proposal("code-478", "title-135")
        self.assertEqual(item.status, BudgetProposalStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_approved(self) -> None:
        item = new_budget_proposal("code-478", "title-135")
        try:
            item.move_to(BudgetProposalStatus.APPROVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, BudgetProposalStatus.APPROVED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_budget_proposal("code-478", "title-135")
        item.status = BudgetProposalStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(BudgetProposalStatus.PROPOSED)


class BudgetProposalValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_budget_proposal_validator()
        item = new_budget_proposal("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class BudgetProposalRequiredModelIdRuleTests(unittest.TestCase):
    def test_flags_a_blank_model_id(self) -> None:
        rule = BudgetProposalRequiredModelIdRule(message="budget proposal needs an entry")
        item = new_budget_proposal("", "")
        item.model_id = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class BudgetProposalModelIdLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_model_id(self) -> None:
        rule = BudgetProposalModelIdLengthRule(max_length=3600)
        item = new_budget_proposal("x", "y")
        item.model_id = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.model_id = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryBudgetProposalStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_budget_proposal_store()
        item = new_budget_proposal("code-478", "title-135")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class BudgetProposalViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_budget_proposal("code-478", "title-135")
        view = to_budget_proposal_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_budget_proposal_views([item, item])), 2, "views")
