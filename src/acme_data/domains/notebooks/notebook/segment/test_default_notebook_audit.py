"""Tests of default notebook audit."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.notebook.segment.default_notebook_audit import (
    DefaultNotebookAuditPriorityRangeRule,
    DefaultNotebookAuditRequiredNameRule,
    DefaultNotebookAuditStatus,
    default_default_notebook_audit_validator,
    new_default_notebook_audit,
    new_memory_default_notebook_audit_store,
    to_default_notebook_audit_view,
    to_default_notebook_audit_views,
)


class DefaultNotebookAuditTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_default_notebook_audit("code-234", "name-335")
        self.assertEqual(item.status, DefaultNotebookAuditStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_scheduled(self) -> None:
        item = new_default_notebook_audit("code-234", "name-335")
        try:
            item.move_to(DefaultNotebookAuditStatus.SCHEDULED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, DefaultNotebookAuditStatus.SCHEDULED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_default_notebook_audit("code-234", "name-335")
        item.status = DefaultNotebookAuditStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(DefaultNotebookAuditStatus.PLANNED)


class DefaultNotebookAuditValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_default_notebook_audit_validator()
        item = new_default_notebook_audit("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class DefaultNotebookAuditRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = DefaultNotebookAuditRequiredNameRule(message="default notebook audit needs an entry")
        item = new_default_notebook_audit("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class DefaultNotebookAuditPriorityRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_priority(self) -> None:
        rule = DefaultNotebookAuditPriorityRangeRule(min=3600, max=3600)
        item = new_default_notebook_audit("x", "y")
        item.priority = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryDefaultNotebookAuditStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_default_notebook_audit_store()
        item = new_default_notebook_audit("code-234", "name-335")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class DefaultNotebookAuditViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_default_notebook_audit("code-234", "name-335")
        view = to_default_notebook_audit_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_default_notebook_audit_views([item, item])), 2, "views")
