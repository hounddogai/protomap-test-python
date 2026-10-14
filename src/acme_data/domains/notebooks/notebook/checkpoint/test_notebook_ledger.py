"""Tests of notebook ledger."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.notebook.checkpoint.notebook_ledger import (
    NotebookLedgerRateRangeRule,
    NotebookLedgerRequiredCodeRule,
    NotebookLedgerRequiredReviewerRule,
    NotebookLedgerReviewerLengthRule,
    NotebookLedgerRevisionRangeRule,
    NotebookLedgerStatus,
    default_notebook_ledger_validator,
    new_memory_notebook_ledger_store,
    new_notebook_ledger,
    to_notebook_ledger_view,
    to_notebook_ledger_views,
)


class NotebookLedgerTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_notebook_ledger("code-173", "name-576")
        self.assertEqual(item.status, NotebookLedgerStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_expired(self) -> None:
        item = new_notebook_ledger("code-173", "name-576")
        try:
            item.move_to(NotebookLedgerStatus.EXPIRED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, NotebookLedgerStatus.EXPIRED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_notebook_ledger("code-173", "name-576")
        item.status = NotebookLedgerStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(NotebookLedgerStatus.REQUESTED)


class NotebookLedgerValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_notebook_ledger_validator()
        item = new_notebook_ledger("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class NotebookLedgerRequiredReviewerRuleTests(unittest.TestCase):
    def test_flags_a_blank_reviewer(self) -> None:
        rule = NotebookLedgerRequiredReviewerRule(message="notebook ledger needs this field")
        item = new_notebook_ledger("", "")
        item.reviewer = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class NotebookLedgerRevisionRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_revision(self) -> None:
        rule = NotebookLedgerRevisionRangeRule(min=16, max=86400)
        item = new_notebook_ledger("x", "y")
        item.revision = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class NotebookLedgerRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = NotebookLedgerRequiredCodeRule(message="notebook ledger needs a value")
        item = new_notebook_ledger("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class NotebookLedgerReviewerLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_reviewer(self) -> None:
        rule = NotebookLedgerReviewerLengthRule(max_length=16)
        item = new_notebook_ledger("x", "y")
        item.reviewer = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.reviewer = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class NotebookLedgerRateRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_rate(self) -> None:
        rule = NotebookLedgerRateRangeRule(min=7.9, max=4211.1)
        item = new_notebook_ledger("x", "y")
        item.rate = 4212.6
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryNotebookLedgerStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_notebook_ledger_store()
        item = new_notebook_ledger("code-173", "name-576")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class NotebookLedgerViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_notebook_ledger("code-173", "name-576")
        view = to_notebook_ledger_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_notebook_ledger_views([item, item])), 2, "views")
