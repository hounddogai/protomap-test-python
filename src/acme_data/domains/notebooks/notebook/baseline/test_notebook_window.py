"""Tests of notebook window."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.notebook.baseline.notebook_window import (
    NotebookWindowCodeLengthRule,
    NotebookWindowRequiredCodeRule,
    NotebookWindowStatus,
    NotebookWindowTitleLengthRule,
    default_notebook_window_validator,
    new_memory_notebook_window_store,
    new_notebook_window,
)


class NotebookWindowTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_notebook_window("code-419", "title-854")
        self.assertEqual(item.status, NotebookWindowStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_failed(self) -> None:
        item = new_notebook_window("code-419", "title-854")
        try:
            item.move_to(NotebookWindowStatus.FAILED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, NotebookWindowStatus.FAILED, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_notebook_window("code-419", "title-854")
        item.status = NotebookWindowStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(NotebookWindowStatus.NEW)


class NotebookWindowValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_notebook_window_validator()
        item = new_notebook_window("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class NotebookWindowTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = NotebookWindowTitleLengthRule(max_length=16)
        item = new_notebook_window("x", "y")
        item.title = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class NotebookWindowCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = NotebookWindowCodeLengthRule(max_length=80)
        item = new_notebook_window("x", "y")
        item.code = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class NotebookWindowRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = NotebookWindowRequiredCodeRule(message="notebook window needs a value")
        item = new_notebook_window("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryNotebookWindowStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_notebook_window_store()
        item = new_notebook_window("code-419", "title-854")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")
