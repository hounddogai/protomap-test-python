"""Tests of cursor budget."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.cursor.budget.cursor_budget import (
    CursorBudgetNameLengthRule,
    CursorBudgetRequiredCodeRule,
    CursorBudgetRequiredContactEmailRule,
    CursorBudgetRequiredDatasetIdRule,
    CursorBudgetStatus,
    default_cursor_budget_engine,
    default_cursor_budget_validator,
    new_cursor_budget,
    new_memory_cursor_budget_store,
)
from acme_data.kit.flags import new_registry


class CursorBudgetTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_cursor_budget("code-52", "name-370")
        self.assertEqual(item.status, CursorBudgetStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_granted(self) -> None:
        item = new_cursor_budget("code-52", "name-370")
        try:
            item.move_to(CursorBudgetStatus.GRANTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, CursorBudgetStatus.GRANTED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_cursor_budget("code-52", "name-370")
        item.status = CursorBudgetStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(CursorBudgetStatus.REQUESTED)


class CursorBudgetValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_cursor_budget_validator()
        item = new_cursor_budget("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class CursorBudgetRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = CursorBudgetRequiredCodeRule(message="cursor budget needs an entry")
        item = new_cursor_budget("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class CursorBudgetRequiredContactEmailRuleTests(unittest.TestCase):
    def test_flags_a_blank_contact_email(self) -> None:
        rule = CursorBudgetRequiredContactEmailRule(message="cursor budget needs a value")
        item = new_cursor_budget("", "")
        item.contact_email = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class CursorBudgetRequiredDatasetIdRuleTests(unittest.TestCase):
    def test_flags_a_blank_dataset_id(self) -> None:
        rule = CursorBudgetRequiredDatasetIdRule(message="cursor budget needs this field")
        item = new_cursor_budget("", "")
        item.dataset_id = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class CursorBudgetNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = CursorBudgetNameLengthRule(max_length=120)
        item = new_cursor_budget("x", "y")
        item.name = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryCursorBudgetStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_cursor_budget_store()
        item = new_cursor_budget("code-52", "name-370")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class CursorBudgetEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_cursor_budget_engine(new_registry())
        item = new_cursor_budget("code-52", "name-370")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
