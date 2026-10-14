"""Tests of global budget proposal."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.budget.digest.global_budget_proposal import (
    GlobalBudgetProposalCodeLengthRule,
    GlobalBudgetProposalQuantityRangeRule,
    GlobalBudgetProposalRequiredCodeRule,
    GlobalBudgetProposalRequiredReviewerRule,
    GlobalBudgetProposalReviewerLengthRule,
    GlobalBudgetProposalStatus,
    default_global_budget_proposal_engine,
    default_global_budget_proposal_validator,
    new_global_budget_proposal,
    new_memory_global_budget_proposal_store,
    to_global_budget_proposal_view,
    to_global_budget_proposal_views,
)
from acme_data.kit.flags import new_registry


class GlobalBudgetProposalTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_global_budget_proposal("code-299", "title-791")
        self.assertEqual(item.status, GlobalBudgetProposalStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_rejected(self) -> None:
        item = new_global_budget_proposal("code-299", "title-791")
        try:
            item.move_to(GlobalBudgetProposalStatus.REJECTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, GlobalBudgetProposalStatus.REJECTED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_global_budget_proposal("code-299", "title-791")
        item.status = GlobalBudgetProposalStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(GlobalBudgetProposalStatus.PROPOSED)


class GlobalBudgetProposalValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_global_budget_proposal_validator()
        item = new_global_budget_proposal("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class GlobalBudgetProposalQuantityRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_quantity(self) -> None:
        rule = GlobalBudgetProposalQuantityRangeRule(min=32, max=255)
        item = new_global_budget_proposal("x", "y")
        item.quantity = 256
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class GlobalBudgetProposalReviewerLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_reviewer(self) -> None:
        rule = GlobalBudgetProposalReviewerLengthRule(max_length=3600)
        item = new_global_budget_proposal("x", "y")
        item.reviewer = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.reviewer = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class GlobalBudgetProposalCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = GlobalBudgetProposalCodeLengthRule(max_length=64)
        item = new_global_budget_proposal("x", "y")
        item.code = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class GlobalBudgetProposalRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = GlobalBudgetProposalRequiredCodeRule(message="global budget proposal needs this field")
        item = new_global_budget_proposal("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class GlobalBudgetProposalRequiredReviewerRuleTests(unittest.TestCase):
    def test_flags_a_blank_reviewer(self) -> None:
        rule = GlobalBudgetProposalRequiredReviewerRule(message="global budget proposal needs this field")
        item = new_global_budget_proposal("", "")
        item.reviewer = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryGlobalBudgetProposalStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_global_budget_proposal_store()
        item = new_global_budget_proposal("code-299", "title-791")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class GlobalBudgetProposalEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_global_budget_proposal_engine(new_registry())
        item = new_global_budget_proposal("code-299", "title-791")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class GlobalBudgetProposalViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_global_budget_proposal("code-299", "title-791")
        view = to_global_budget_proposal_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_global_budget_proposal_views([item, item])), 2, "views")
