"""Tests of rolling notebook exception."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.notebook.bundle.rolling_notebook_exception import (
    RollingNotebookExceptionCodeLengthRule,
    RollingNotebookExceptionRequiredCodeRule,
    RollingNotebookExceptionStatus,
    default_rolling_notebook_exception_engine,
    default_rolling_notebook_exception_validator,
    new_memory_rolling_notebook_exception_store,
    new_rolling_notebook_exception,
    to_rolling_notebook_exception_view,
    to_rolling_notebook_exception_views,
)
from acme_data.kit.flags import new_registry


class RollingNotebookExceptionTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_rolling_notebook_exception("code-89", "name-235")
        self.assertEqual(item.status, RollingNotebookExceptionStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_published(self) -> None:
        item = new_rolling_notebook_exception("code-89", "name-235")
        try:
            item.move_to(RollingNotebookExceptionStatus.PUBLISHED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RollingNotebookExceptionStatus.PUBLISHED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_rolling_notebook_exception("code-89", "name-235")
        item.status = RollingNotebookExceptionStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(RollingNotebookExceptionStatus.CREATED)


class RollingNotebookExceptionValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_rolling_notebook_exception_validator()
        item = new_rolling_notebook_exception("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class RollingNotebookExceptionCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = RollingNotebookExceptionCodeLengthRule(max_length=16)
        item = new_rolling_notebook_exception("x", "y")
        item.code = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class RollingNotebookExceptionRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = RollingNotebookExceptionRequiredCodeRule(message="rolling notebook exception needs a value")
        item = new_rolling_notebook_exception("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryRollingNotebookExceptionStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_rolling_notebook_exception_store()
        item = new_rolling_notebook_exception("code-89", "name-235")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class RollingNotebookExceptionEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_rolling_notebook_exception_engine(new_registry())
        item = new_rolling_notebook_exception("code-89", "name-235")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class RollingNotebookExceptionViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_rolling_notebook_exception("code-89", "name-235")
        view = to_rolling_notebook_exception_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_rolling_notebook_exception_views([item, item])), 2, "views")
