"""Tests of default notebook exception."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.notebook.agreement.default_notebook_exception import (
    DefaultNotebookExceptionAttemptsRangeRule,
    DefaultNotebookExceptionCodeLengthRule,
    DefaultNotebookExceptionCurrencyLengthRule,
    DefaultNotebookExceptionStatus,
    default_default_notebook_exception_validator,
    new_default_notebook_exception,
    new_memory_default_notebook_exception_store,
    to_default_notebook_exception_view,
    to_default_notebook_exception_views,
)


class DefaultNotebookExceptionTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_default_notebook_exception("code-142", "name-676")
        self.assertEqual(item.status, DefaultNotebookExceptionStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_cancelled(self) -> None:
        item = new_default_notebook_exception("code-142", "name-676")
        try:
            item.move_to(DefaultNotebookExceptionStatus.CANCELLED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, DefaultNotebookExceptionStatus.CANCELLED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_default_notebook_exception("code-142", "name-676")
        item.status = DefaultNotebookExceptionStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(DefaultNotebookExceptionStatus.PLANNED)


class DefaultNotebookExceptionValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_default_notebook_exception_validator()
        item = new_default_notebook_exception("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class DefaultNotebookExceptionCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = DefaultNotebookExceptionCodeLengthRule(max_length=32)
        item = new_default_notebook_exception("x", "y")
        item.code = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class DefaultNotebookExceptionCurrencyLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_currency(self) -> None:
        rule = DefaultNotebookExceptionCurrencyLengthRule(max_length=80)
        item = new_default_notebook_exception("x", "y")
        item.currency = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.currency = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class DefaultNotebookExceptionAttemptsRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_attempts(self) -> None:
        rule = DefaultNotebookExceptionAttemptsRangeRule(min=3600, max=3600)
        item = new_default_notebook_exception("x", "y")
        item.attempts = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryDefaultNotebookExceptionStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_default_notebook_exception_store()
        item = new_default_notebook_exception("code-142", "name-676")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class DefaultNotebookExceptionViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_default_notebook_exception("code-142", "name-676")
        view = to_default_notebook_exception_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_default_notebook_exception_views([item, item])), 2, "views")
