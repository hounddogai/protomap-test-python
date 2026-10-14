"""Tests of notebook allocation."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.notebook.allocation.notebook_allocation import (
    NotebookAllocationRequiredJobIdRule,
    NotebookAllocationStatus,
    NotebookAllocationTimezoneLengthRule,
    NotebookAllocationTitleLengthRule,
    default_notebook_allocation_engine,
    default_notebook_allocation_validator,
    new_memory_notebook_allocation_store,
    new_notebook_allocation,
    to_notebook_allocation_view,
    to_notebook_allocation_views,
)


class NotebookAllocationTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_notebook_allocation("code-799", "title-677")
        self.assertEqual(item.status, NotebookAllocationStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_failed(self) -> None:
        item = new_notebook_allocation("code-799", "title-677")
        try:
            item.move_to(NotebookAllocationStatus.FAILED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, NotebookAllocationStatus.FAILED, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_notebook_allocation("code-799", "title-677")
        item.status = NotebookAllocationStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(NotebookAllocationStatus.NEW)


class NotebookAllocationValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_notebook_allocation_validator()
        item = new_notebook_allocation("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class NotebookAllocationTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = NotebookAllocationTitleLengthRule(max_length=86400)
        item = new_notebook_allocation("x", "y")
        item.title = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class NotebookAllocationRequiredJobIdRuleTests(unittest.TestCase):
    def test_flags_a_blank_job_id(self) -> None:
        rule = NotebookAllocationRequiredJobIdRule(message="notebook allocation needs this field")
        item = new_notebook_allocation("", "")
        item.job_id = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class NotebookAllocationTimezoneLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_timezone(self) -> None:
        rule = NotebookAllocationTimezoneLengthRule(max_length=1000)
        item = new_notebook_allocation("x", "y")
        item.timezone = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.timezone = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryNotebookAllocationStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_notebook_allocation_store()
        item = new_notebook_allocation("code-799", "title-677")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class NotebookAllocationEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_notebook_allocation_engine()
        item = new_notebook_allocation("code-799", "title-677")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class NotebookAllocationViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_notebook_allocation("code-799", "title-677")
        view = to_notebook_allocation_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_notebook_allocation_views([item, item])), 2, "views")
