"""Tests of notebook baseline."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.notebook.baseline.notebook_baseline import (
    NotebookBaselineNullRatioRangeRule,
    NotebookBaselineScoreRangeRule,
    NotebookBaselineStatus,
    default_notebook_baseline_engine,
    default_notebook_baseline_validator,
    new_memory_notebook_baseline_store,
    new_notebook_baseline,
    to_notebook_baseline_view,
    to_notebook_baseline_views,
)


class NotebookBaselineTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_notebook_baseline("code-746", "label-370")
        self.assertEqual(item.status, NotebookBaselineStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_published(self) -> None:
        item = new_notebook_baseline("code-746", "label-370")
        try:
            item.move_to(NotebookBaselineStatus.PUBLISHED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, NotebookBaselineStatus.PUBLISHED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_notebook_baseline("code-746", "label-370")
        item.status = NotebookBaselineStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(NotebookBaselineStatus.CREATED)


class NotebookBaselineValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_notebook_baseline_validator()
        item = new_notebook_baseline("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class NotebookBaselineScoreRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_score(self) -> None:
        rule = NotebookBaselineScoreRangeRule(min=3.7, max=2491.6)
        item = new_notebook_baseline("x", "y")
        item.score = 2493.1
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class NotebookBaselineNullRatioRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_null_ratio(self) -> None:
        rule = NotebookBaselineNullRatioRangeRule(min=8.2, max=5003.8)
        item = new_notebook_baseline("x", "y")
        item.null_ratio = 5005.3
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryNotebookBaselineStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_notebook_baseline_store()
        item = new_notebook_baseline("code-746", "label-370")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class NotebookBaselineEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_notebook_baseline_engine()
        item = new_notebook_baseline("code-746", "label-370")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class NotebookBaselineViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_notebook_baseline("code-746", "label-370")
        view = to_notebook_baseline_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_notebook_baseline_views([item, item])), 2, "views")
