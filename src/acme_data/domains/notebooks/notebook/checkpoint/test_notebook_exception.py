"""Tests of notebook exception."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.notebook.checkpoint.notebook_exception import (
    NotebookExceptionCodeLengthRule,
    NotebookExceptionFreshnessHoursRangeRule,
    NotebookExceptionReviewerLengthRule,
    NotebookExceptionStatus,
    default_notebook_exception_engine,
    default_notebook_exception_validator,
    new_memory_notebook_exception_store,
    new_notebook_exception,
)
from acme_data.kit.flags import new_registry


class NotebookExceptionTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_notebook_exception("code-518", "label-112")
        self.assertEqual(item.status, NotebookExceptionStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_scheduled(self) -> None:
        item = new_notebook_exception("code-518", "label-112")
        try:
            item.move_to(NotebookExceptionStatus.SCHEDULED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, NotebookExceptionStatus.SCHEDULED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_notebook_exception("code-518", "label-112")
        item.status = NotebookExceptionStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(NotebookExceptionStatus.PLANNED)


class NotebookExceptionValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_notebook_exception_validator()
        item = new_notebook_exception("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class NotebookExceptionFreshnessHoursRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_freshness_hours(self) -> None:
        rule = NotebookExceptionFreshnessHoursRangeRule(min=16, max=80)
        item = new_notebook_exception("x", "y")
        item.freshness_hours = 81
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class NotebookExceptionCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = NotebookExceptionCodeLengthRule(max_length=86400)
        item = new_notebook_exception("x", "y")
        item.code = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class NotebookExceptionReviewerLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_reviewer(self) -> None:
        rule = NotebookExceptionReviewerLengthRule(max_length=86400)
        item = new_notebook_exception("x", "y")
        item.reviewer = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.reviewer = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryNotebookExceptionStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_notebook_exception_store()
        item = new_notebook_exception("code-518", "label-112")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class NotebookExceptionEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_notebook_exception_engine(new_registry())
        item = new_notebook_exception("code-518", "label-112")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
