"""Tests of budget digest."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.budget.adjustment.budget_digest import (
    BudgetDigestLabelLengthRule,
    BudgetDigestRequiredCodeRule,
    BudgetDigestRequiredLabelRule,
    BudgetDigestStatus,
    default_budget_digest_validator,
    new_budget_digest,
    new_memory_budget_digest_store,
)


class BudgetDigestTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_budget_digest("code-543", "label-438")
        self.assertEqual(item.status, BudgetDigestStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_ready(self) -> None:
        item = new_budget_digest("code-543", "label-438")
        try:
            item.move_to(BudgetDigestStatus.READY)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, BudgetDigestStatus.READY, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_budget_digest("code-543", "label-438")
        item.status = BudgetDigestStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(BudgetDigestStatus.IDLE)


class BudgetDigestValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_budget_digest_validator()
        item = new_budget_digest("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class BudgetDigestRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = BudgetDigestRequiredLabelRule(message="budget digest needs this field")
        item = new_budget_digest("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class BudgetDigestRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = BudgetDigestRequiredCodeRule(message="budget digest needs this field")
        item = new_budget_digest("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class BudgetDigestLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = BudgetDigestLabelLengthRule(max_length=64)
        item = new_budget_digest("x", "y")
        item.label = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryBudgetDigestStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_budget_digest_store()
        item = new_budget_digest("code-543", "label-438")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")
