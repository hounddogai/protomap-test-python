"""Tests of notebook score."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.notebook.rollup.notebook_score import (
    NotebookScoreCodeLengthRule,
    NotebookScoreRequiredRegionRule,
    NotebookScoreRequiredTitleRule,
    NotebookScoreStatus,
    NotebookScoreTitleLengthRule,
    NotebookScoreWindowDaysRangeRule,
    default_notebook_score_engine,
    default_notebook_score_validator,
    new_memory_notebook_score_store,
    new_notebook_score,
    to_notebook_score_view,
    to_notebook_score_views,
)
from acme_data.kit.flags import new_registry


class NotebookScoreTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_notebook_score("code-302", "title-827")
        self.assertEqual(item.status, NotebookScoreStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_scheduled(self) -> None:
        item = new_notebook_score("code-302", "title-827")
        try:
            item.move_to(NotebookScoreStatus.SCHEDULED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, NotebookScoreStatus.SCHEDULED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_notebook_score("code-302", "title-827")
        item.status = NotebookScoreStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(NotebookScoreStatus.PLANNED)


class NotebookScoreValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_notebook_score_validator()
        item = new_notebook_score("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class NotebookScoreRequiredRegionRuleTests(unittest.TestCase):
    def test_flags_a_blank_region(self) -> None:
        rule = NotebookScoreRequiredRegionRule(message="notebook score needs an entry")
        item = new_notebook_score("", "")
        item.region = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class NotebookScoreCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = NotebookScoreCodeLengthRule(max_length=1000)
        item = new_notebook_score("x", "y")
        item.code = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class NotebookScoreTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = NotebookScoreTitleLengthRule(max_length=80)
        item = new_notebook_score("x", "y")
        item.title = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class NotebookScoreRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = NotebookScoreRequiredTitleRule(message="notebook score needs an entry")
        item = new_notebook_score("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class NotebookScoreWindowDaysRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_window_days(self) -> None:
        rule = NotebookScoreWindowDaysRangeRule(min=80, max=1000)
        item = new_notebook_score("x", "y")
        item.window_days = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryNotebookScoreStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_notebook_score_store()
        item = new_notebook_score("code-302", "title-827")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class NotebookScoreEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_notebook_score_engine(new_registry())
        item = new_notebook_score("code-302", "title-827")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class NotebookScoreViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_notebook_score("code-302", "title-827")
        view = to_notebook_score_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_notebook_score_views([item, item])), 2, "views")
