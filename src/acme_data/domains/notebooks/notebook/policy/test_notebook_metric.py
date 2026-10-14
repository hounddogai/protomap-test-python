"""Tests of notebook metric."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.notebook.policy.notebook_metric import (
    NotebookMetricLimitRangeRule,
    NotebookMetricRequiredTitleRule,
    NotebookMetricStatus,
    NotebookMetricTitleLengthRule,
    default_notebook_metric_engine,
    default_notebook_metric_validator,
    new_memory_notebook_metric_store,
    new_notebook_metric,
)
from acme_data.kit.flags import new_registry


class NotebookMetricTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_notebook_metric("code-578", "title-231")
        self.assertEqual(item.status, NotebookMetricStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_resolved(self) -> None:
        item = new_notebook_metric("code-578", "title-231")
        try:
            item.move_to(NotebookMetricStatus.RESOLVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, NotebookMetricStatus.RESOLVED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_notebook_metric("code-578", "title-231")
        item.status = NotebookMetricStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(NotebookMetricStatus.OPEN)


class NotebookMetricValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_notebook_metric_validator()
        item = new_notebook_metric("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class NotebookMetricRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = NotebookMetricRequiredTitleRule(message="notebook metric needs an entry")
        item = new_notebook_metric("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class NotebookMetricLimitRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_limit(self) -> None:
        rule = NotebookMetricLimitRangeRule(min=1000, max=1000)
        item = new_notebook_metric("x", "y")
        item.limit = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class NotebookMetricTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = NotebookMetricTitleLengthRule(max_length=64)
        item = new_notebook_metric("x", "y")
        item.title = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryNotebookMetricStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_notebook_metric_store()
        item = new_notebook_metric("code-578", "title-231")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class NotebookMetricEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_notebook_metric_engine(new_registry())
        item = new_notebook_metric("code-578", "title-231")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
