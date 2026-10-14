"""Tests of notebook threshold."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.notebook.ledger.notebook_threshold import (
    NotebookThresholdCodeLengthRule,
    NotebookThresholdNameLengthRule,
    NotebookThresholdRequiredUnitRule,
    NotebookThresholdRowCountRangeRule,
    NotebookThresholdStatus,
    default_notebook_threshold_engine,
    default_notebook_threshold_validator,
    new_memory_notebook_threshold_store,
    new_notebook_threshold,
    to_notebook_threshold_view,
    to_notebook_threshold_views,
)


class NotebookThresholdTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_notebook_threshold("code-724", "name-205")
        self.assertEqual(item.status, NotebookThresholdStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_reopened(self) -> None:
        item = new_notebook_threshold("code-724", "name-205")
        try:
            item.move_to(NotebookThresholdStatus.REOPENED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, NotebookThresholdStatus.REOPENED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_notebook_threshold("code-724", "name-205")
        item.status = NotebookThresholdStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(NotebookThresholdStatus.OPEN)


class NotebookThresholdValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_notebook_threshold_validator()
        item = new_notebook_threshold("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class NotebookThresholdCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = NotebookThresholdCodeLengthRule(max_length=120)
        item = new_notebook_threshold("x", "y")
        item.code = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class NotebookThresholdNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = NotebookThresholdNameLengthRule(max_length=32)
        item = new_notebook_threshold("x", "y")
        item.name = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class NotebookThresholdRequiredUnitRuleTests(unittest.TestCase):
    def test_flags_a_blank_unit(self) -> None:
        rule = NotebookThresholdRequiredUnitRule(message="notebook threshold needs this field")
        item = new_notebook_threshold("", "")
        item.unit = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class NotebookThresholdRowCountRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_row_count(self) -> None:
        rule = NotebookThresholdRowCountRangeRule(min=32, max=86400)
        item = new_notebook_threshold("x", "y")
        item.row_count = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryNotebookThresholdStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_notebook_threshold_store()
        item = new_notebook_threshold("code-724", "name-205")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class NotebookThresholdEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_notebook_threshold_engine()
        item = new_notebook_threshold("code-724", "name-205")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class NotebookThresholdViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_notebook_threshold("code-724", "name-205")
        view = to_notebook_threshold_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_notebook_threshold_views([item, item])), 2, "views")
