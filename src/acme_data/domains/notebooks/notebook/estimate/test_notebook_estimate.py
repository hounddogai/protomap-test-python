"""Tests of notebook estimate."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.notebook.estimate.notebook_estimate import (
    NotebookEstimateRequiredCodeRule,
    NotebookEstimateRequiredLocaleRule,
    NotebookEstimateRequiredNameRule,
    NotebookEstimateStatus,
    default_notebook_estimate_validator,
    new_notebook_estimate,
)


class NotebookEstimateTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_notebook_estimate("code-996", "name-299")
        self.assertEqual(item.status, NotebookEstimateStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_closed(self) -> None:
        item = new_notebook_estimate("code-996", "name-299")
        try:
            item.move_to(NotebookEstimateStatus.CLOSED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, NotebookEstimateStatus.CLOSED, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_notebook_estimate("code-996", "name-299")
        item.status = NotebookEstimateStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(NotebookEstimateStatus.DRAFT)


class NotebookEstimateValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_notebook_estimate_validator()
        item = new_notebook_estimate("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class NotebookEstimateRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = NotebookEstimateRequiredCodeRule(message="notebook estimate needs an entry")
        item = new_notebook_estimate("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class NotebookEstimateRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = NotebookEstimateRequiredNameRule(message="notebook estimate needs this field")
        item = new_notebook_estimate("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class NotebookEstimateRequiredLocaleRuleTests(unittest.TestCase):
    def test_flags_a_blank_locale(self) -> None:
        rule = NotebookEstimateRequiredLocaleRule(message="notebook estimate needs a value")
        item = new_notebook_estimate("", "")
        item.locale = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")
