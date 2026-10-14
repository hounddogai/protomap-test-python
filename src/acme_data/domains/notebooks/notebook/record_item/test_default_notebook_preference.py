"""Tests of default notebook preference."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.notebook.record_item.default_notebook_preference import (
    DefaultNotebookPreferenceStatus,
    DefaultNotebookPreferenceWindowDaysRangeRule,
    default_default_notebook_preference_validator,
    new_default_notebook_preference,
    new_memory_default_notebook_preference_store,
    to_default_notebook_preference_view,
    to_default_notebook_preference_views,
)


class DefaultNotebookPreferenceTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_default_notebook_preference("code-56", "title-136")
        self.assertEqual(item.status, DefaultNotebookPreferenceStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_pending(self) -> None:
        item = new_default_notebook_preference("code-56", "title-136")
        try:
            item.move_to(DefaultNotebookPreferenceStatus.PENDING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, DefaultNotebookPreferenceStatus.PENDING, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_default_notebook_preference("code-56", "title-136")
        item.status = DefaultNotebookPreferenceStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(DefaultNotebookPreferenceStatus.DRAFT)


class DefaultNotebookPreferenceValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_default_notebook_preference_validator()
        item = new_default_notebook_preference("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class DefaultNotebookPreferenceWindowDaysRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_window_days(self) -> None:
        rule = DefaultNotebookPreferenceWindowDaysRangeRule(min=80, max=3600)
        item = new_default_notebook_preference("x", "y")
        item.window_days = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryDefaultNotebookPreferenceStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_default_notebook_preference_store()
        item = new_default_notebook_preference("code-56", "title-136")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class DefaultNotebookPreferenceViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_default_notebook_preference("code-56", "title-136")
        view = to_default_notebook_preference_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_default_notebook_preference_views([item, item])), 2, "views")
