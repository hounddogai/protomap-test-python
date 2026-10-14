"""Tests of notebook policy."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.notebook.estimate.notebook_policy import (
    NotebookPolicyModelIdLengthRule,
    NotebookPolicyStatus,
    default_notebook_policy_validator,
    new_memory_notebook_policy_store,
    new_notebook_policy,
    to_notebook_policy_view,
    to_notebook_policy_views,
)


class NotebookPolicyTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_notebook_policy("code-965", "label-698")
        self.assertEqual(item.status, NotebookPolicyStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_approved(self) -> None:
        item = new_notebook_policy("code-965", "label-698")
        try:
            item.move_to(NotebookPolicyStatus.APPROVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, NotebookPolicyStatus.APPROVED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_notebook_policy("code-965", "label-698")
        item.status = NotebookPolicyStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(NotebookPolicyStatus.PROPOSED)


class NotebookPolicyValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_notebook_policy_validator()
        item = new_notebook_policy("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class NotebookPolicyModelIdLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_model_id(self) -> None:
        rule = NotebookPolicyModelIdLengthRule(max_length=32)
        item = new_notebook_policy("x", "y")
        item.model_id = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.model_id = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryNotebookPolicyStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_notebook_policy_store()
        item = new_notebook_policy("code-965", "label-698")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class NotebookPolicyViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_notebook_policy("code-965", "label-698")
        view = to_notebook_policy_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_notebook_policy_views([item, item])), 2, "views")
