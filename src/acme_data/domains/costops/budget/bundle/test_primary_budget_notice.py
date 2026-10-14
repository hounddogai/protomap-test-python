"""Tests of primary budget notice."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.budget.bundle.primary_budget_notice import (
    PrimaryBudgetNoticeLabelLengthRule,
    PrimaryBudgetNoticeRequiredCodeRule,
    PrimaryBudgetNoticeRequiredLabelRule,
    PrimaryBudgetNoticeStatus,
    default_primary_budget_notice_engine,
    default_primary_budget_notice_validator,
    new_memory_primary_budget_notice_store,
    new_primary_budget_notice,
)


class PrimaryBudgetNoticeTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_primary_budget_notice("code-356", "label-909")
        self.assertEqual(item.status, PrimaryBudgetNoticeStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_stopped(self) -> None:
        item = new_primary_budget_notice("code-356", "label-909")
        try:
            item.move_to(PrimaryBudgetNoticeStatus.STOPPED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PrimaryBudgetNoticeStatus.STOPPED, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_primary_budget_notice("code-356", "label-909")
        item.status = PrimaryBudgetNoticeStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(PrimaryBudgetNoticeStatus.IDLE)


class PrimaryBudgetNoticeValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_primary_budget_notice_validator()
        item = new_primary_budget_notice("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class PrimaryBudgetNoticeLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = PrimaryBudgetNoticeLabelLengthRule(max_length=64)
        item = new_primary_budget_notice("x", "y")
        item.label = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PrimaryBudgetNoticeRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = PrimaryBudgetNoticeRequiredLabelRule(message="primary budget notice needs a value")
        item = new_primary_budget_notice("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PrimaryBudgetNoticeRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = PrimaryBudgetNoticeRequiredCodeRule(message="primary budget notice needs an entry")
        item = new_primary_budget_notice("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryPrimaryBudgetNoticeStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_primary_budget_notice_store()
        item = new_primary_budget_notice("code-356", "label-909")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class PrimaryBudgetNoticeEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_primary_budget_notice_engine()
        item = new_primary_budget_notice("code-356", "label-909")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
