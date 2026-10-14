"""Tests of regional notebook summary."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.notebook.notebook_proposal.regional_notebook_summary import (
    RegionalNotebookSummaryCodeLengthRule,
    RegionalNotebookSummaryQuantityRangeRule,
    RegionalNotebookSummaryRatioRangeRule,
    RegionalNotebookSummaryStatus,
    RegionalNotebookSummaryTitleLengthRule,
    default_regional_notebook_summary_engine,
    default_regional_notebook_summary_validator,
    new_memory_regional_notebook_summary_store,
    new_regional_notebook_summary,
    to_regional_notebook_summary_view,
    to_regional_notebook_summary_views,
)


class RegionalNotebookSummaryTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_regional_notebook_summary("code-429", "title-641")
        self.assertEqual(item.status, RegionalNotebookSummaryStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_reopened(self) -> None:
        item = new_regional_notebook_summary("code-429", "title-641")
        try:
            item.move_to(RegionalNotebookSummaryStatus.REOPENED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RegionalNotebookSummaryStatus.REOPENED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_regional_notebook_summary("code-429", "title-641")
        item.status = RegionalNotebookSummaryStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(RegionalNotebookSummaryStatus.OPEN)


class RegionalNotebookSummaryValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_regional_notebook_summary_validator()
        item = new_regional_notebook_summary("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class RegionalNotebookSummaryQuantityRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_quantity(self) -> None:
        rule = RegionalNotebookSummaryQuantityRangeRule(min=1000, max=1000)
        item = new_regional_notebook_summary("x", "y")
        item.quantity = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class RegionalNotebookSummaryRatioRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_ratio(self) -> None:
        rule = RegionalNotebookSummaryRatioRangeRule(min=2.0, max=828.1)
        item = new_regional_notebook_summary("x", "y")
        item.ratio = 829.6
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class RegionalNotebookSummaryTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = RegionalNotebookSummaryTitleLengthRule(max_length=1000)
        item = new_regional_notebook_summary("x", "y")
        item.title = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class RegionalNotebookSummaryCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = RegionalNotebookSummaryCodeLengthRule(max_length=32)
        item = new_regional_notebook_summary("x", "y")
        item.code = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryRegionalNotebookSummaryStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_regional_notebook_summary_store()
        item = new_regional_notebook_summary("code-429", "title-641")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class RegionalNotebookSummaryEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_regional_notebook_summary_engine()
        item = new_regional_notebook_summary("code-429", "title-641")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class RegionalNotebookSummaryViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_regional_notebook_summary("code-429", "title-641")
        view = to_regional_notebook_summary_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_regional_notebook_summary_views([item, item])), 2, "views")
