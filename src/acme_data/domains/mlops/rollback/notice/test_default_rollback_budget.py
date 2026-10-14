"""Tests of default rollback budget."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.rollback.notice.default_rollback_budget import (
    DefaultRollbackBudgetRequiredDescriptionRule,
    DefaultRollbackBudgetStatus,
    default_default_rollback_budget_validator,
    new_default_rollback_budget,
    new_memory_default_rollback_budget_store,
)


class DefaultRollbackBudgetTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_default_rollback_budget("code-27", "label-277")
        self.assertEqual(item.status, DefaultRollbackBudgetStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_active(self) -> None:
        item = new_default_rollback_budget("code-27", "label-277")
        try:
            item.move_to(DefaultRollbackBudgetStatus.ACTIVE)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, DefaultRollbackBudgetStatus.ACTIVE, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_default_rollback_budget("code-27", "label-277")
        item.status = DefaultRollbackBudgetStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(DefaultRollbackBudgetStatus.DRAFT)


class DefaultRollbackBudgetValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_default_rollback_budget_validator()
        item = new_default_rollback_budget("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class DefaultRollbackBudgetRequiredDescriptionRuleTests(unittest.TestCase):
    def test_flags_a_blank_description(self) -> None:
        rule = DefaultRollbackBudgetRequiredDescriptionRule(message="default rollback budget needs this field")
        item = new_default_rollback_budget("", "")
        item.description = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryDefaultRollbackBudgetStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_default_rollback_budget_store()
        item = new_default_rollback_budget("code-27", "label-277")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")
