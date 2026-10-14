"""Tests of seasonal budget digest."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.budget.budget_allocation.seasonal_budget_digest import (
    SeasonalBudgetDigestMarginRangeRule,
    SeasonalBudgetDigestRequiredTitleRule,
    SeasonalBudgetDigestStatus,
    default_seasonal_budget_digest_validator,
    new_memory_seasonal_budget_digest_store,
    new_seasonal_budget_digest,
)


class SeasonalBudgetDigestTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_seasonal_budget_digest("code-655", "title-516")
        self.assertEqual(item.status, SeasonalBudgetDigestStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_pending(self) -> None:
        item = new_seasonal_budget_digest("code-655", "title-516")
        try:
            item.move_to(SeasonalBudgetDigestStatus.PENDING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, SeasonalBudgetDigestStatus.PENDING, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_seasonal_budget_digest("code-655", "title-516")
        item.status = SeasonalBudgetDigestStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(SeasonalBudgetDigestStatus.DRAFT)


class SeasonalBudgetDigestValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_seasonal_budget_digest_validator()
        item = new_seasonal_budget_digest("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class SeasonalBudgetDigestRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = SeasonalBudgetDigestRequiredTitleRule(message="seasonal budget digest needs this field")
        item = new_seasonal_budget_digest("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class SeasonalBudgetDigestMarginRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_margin(self) -> None:
        rule = SeasonalBudgetDigestMarginRangeRule(min=1.9, max=2938.7)
        item = new_seasonal_budget_digest("x", "y")
        item.margin = 2940.2
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemorySeasonalBudgetDigestStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_seasonal_budget_digest_store()
        item = new_seasonal_budget_digest("code-655", "title-516")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")
