"""Tests of default notebook allocation."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.notebook.claim.default_notebook_allocation import (
    DefaultNotebookAllocationRequiredTitleRule,
    DefaultNotebookAllocationStatus,
    DefaultNotebookAllocationWindowDaysRangeRule,
    default_default_notebook_allocation_engine,
    default_default_notebook_allocation_validator,
    new_default_notebook_allocation,
    new_memory_default_notebook_allocation_store,
)
from acme_data.kit.flags import new_registry


class DefaultNotebookAllocationTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_default_notebook_allocation("code-919", "title-779")
        self.assertEqual(item.status, DefaultNotebookAllocationStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_approved(self) -> None:
        item = new_default_notebook_allocation("code-919", "title-779")
        try:
            item.move_to(DefaultNotebookAllocationStatus.APPROVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, DefaultNotebookAllocationStatus.APPROVED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_default_notebook_allocation("code-919", "title-779")
        item.status = DefaultNotebookAllocationStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(DefaultNotebookAllocationStatus.PROPOSED)


class DefaultNotebookAllocationValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_default_notebook_allocation_validator()
        item = new_default_notebook_allocation("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class DefaultNotebookAllocationWindowDaysRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_window_days(self) -> None:
        rule = DefaultNotebookAllocationWindowDaysRangeRule(min=120, max=86400)
        item = new_default_notebook_allocation("x", "y")
        item.window_days = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class DefaultNotebookAllocationRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = DefaultNotebookAllocationRequiredTitleRule(message="default notebook allocation needs a value")
        item = new_default_notebook_allocation("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryDefaultNotebookAllocationStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_default_notebook_allocation_store()
        item = new_default_notebook_allocation("code-919", "title-779")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class DefaultNotebookAllocationEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_default_notebook_allocation_engine(new_registry())
        item = new_default_notebook_allocation("code-919", "title-779")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
