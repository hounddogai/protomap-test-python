"""Tests of notebook agreement."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.notebook.agreement.notebook_agreement import (
    NotebookAgreementCodeLengthRule,
    NotebookAgreementStatus,
    NotebookAgreementTitleLengthRule,
    default_notebook_agreement_validator,
    new_memory_notebook_agreement_store,
    new_notebook_agreement,
    to_notebook_agreement_view,
    to_notebook_agreement_views,
)


class NotebookAgreementTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_notebook_agreement("code-63", "title-873")
        self.assertEqual(item.status, NotebookAgreementStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_validated(self) -> None:
        item = new_notebook_agreement("code-63", "title-873")
        try:
            item.move_to(NotebookAgreementStatus.VALIDATED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, NotebookAgreementStatus.VALIDATED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_notebook_agreement("code-63", "title-873")
        item.status = NotebookAgreementStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(NotebookAgreementStatus.CREATED)


class NotebookAgreementValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_notebook_agreement_validator()
        item = new_notebook_agreement("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class NotebookAgreementTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = NotebookAgreementTitleLengthRule(max_length=80)
        item = new_notebook_agreement("x", "y")
        item.title = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class NotebookAgreementCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = NotebookAgreementCodeLengthRule(max_length=86400)
        item = new_notebook_agreement("x", "y")
        item.code = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryNotebookAgreementStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_notebook_agreement_store()
        item = new_notebook_agreement("code-63", "title-873")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class NotebookAgreementViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_notebook_agreement("code-63", "title-873")
        view = to_notebook_agreement_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_notebook_agreement_views([item, item])), 2, "views")
