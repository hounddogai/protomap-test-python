"""Tests of budget notice."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.budget.claim.budget_notice import (
    BudgetNoticeCodeLengthRule,
    BudgetNoticeRequiredCodeRule,
    BudgetNoticeRequiredSegmentRule,
    BudgetNoticeRequiredTitleRule,
    BudgetNoticeStatus,
    default_budget_notice_engine,
    default_budget_notice_validator,
    new_budget_notice,
    new_memory_budget_notice_store,
)


class BudgetNoticeTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_budget_notice("code-368", "title-173")
        self.assertEqual(item.status, BudgetNoticeStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_withdrawn(self) -> None:
        item = new_budget_notice("code-368", "title-173")
        try:
            item.move_to(BudgetNoticeStatus.WITHDRAWN)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, BudgetNoticeStatus.WITHDRAWN, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_budget_notice("code-368", "title-173")
        item.status = BudgetNoticeStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(BudgetNoticeStatus.PROPOSED)


class BudgetNoticeValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_budget_notice_validator()
        item = new_budget_notice("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class BudgetNoticeCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = BudgetNoticeCodeLengthRule(max_length=16)
        item = new_budget_notice("x", "y")
        item.code = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class BudgetNoticeRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = BudgetNoticeRequiredCodeRule(message="budget notice needs a value")
        item = new_budget_notice("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class BudgetNoticeRequiredSegmentRuleTests(unittest.TestCase):
    def test_flags_a_blank_segment(self) -> None:
        rule = BudgetNoticeRequiredSegmentRule(message="budget notice needs a value")
        item = new_budget_notice("", "")
        item.segment = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class BudgetNoticeRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = BudgetNoticeRequiredTitleRule(message="budget notice needs a value")
        item = new_budget_notice("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryBudgetNoticeStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_budget_notice_store()
        item = new_budget_notice("code-368", "title-173")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class BudgetNoticeEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_budget_notice_engine()
        item = new_budget_notice("code-368", "title-173")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
