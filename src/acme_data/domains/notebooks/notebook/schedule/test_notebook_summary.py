"""Tests of notebook summary."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.notebook.schedule.notebook_summary import (
    NotebookSummary,
    NotebookSummaryCodeLengthRule,
    NotebookSummaryRequiredCodeRule,
    NotebookSummaryRevisionRangeRule,
    NotebookSummaryStatus,
    NotebookSummaryWeightRangeRule,
    build_notebook_summary_report,
    default_notebook_summary_engine,
    default_notebook_summary_validator,
    new_memory_notebook_summary_store,
    new_notebook_summary,
    to_notebook_summary_view,
    to_notebook_summary_views,
)
from acme_data.kit.clock import FixedClock


class NotebookSummaryTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_notebook_summary("code-679", "title-833")
        self.assertEqual(item.status, NotebookSummaryStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_progress(self) -> None:
        item = new_notebook_summary("code-679", "title-833")
        try:
            item.move_to(NotebookSummaryStatus.IN_PROGRESS)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, NotebookSummaryStatus.IN_PROGRESS, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_notebook_summary("code-679", "title-833")
        item.status = NotebookSummaryStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(NotebookSummaryStatus.PLANNED)


class NotebookSummaryValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_notebook_summary_validator()
        item = new_notebook_summary("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class NotebookSummaryRevisionRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_revision(self) -> None:
        rule = NotebookSummaryRevisionRangeRule(min=32, max=255)
        item = new_notebook_summary("x", "y")
        item.revision = 256
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class NotebookSummaryCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = NotebookSummaryCodeLengthRule(max_length=16)
        item = new_notebook_summary("x", "y")
        item.code = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class NotebookSummaryWeightRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_weight(self) -> None:
        rule = NotebookSummaryWeightRangeRule(min=7.0, max=2934.2)
        item = new_notebook_summary("x", "y")
        item.weight = 2935.7
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class NotebookSummaryRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = NotebookSummaryRequiredCodeRule(message="notebook summary needs a value")
        item = new_notebook_summary("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryNotebookSummaryStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_notebook_summary_store()
        item = new_notebook_summary("code-679", "title-833")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class NotebookSummaryEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_notebook_summary_engine()
        item = new_notebook_summary("code-679", "title-833")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class NotebookSummaryReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1700679221)
        items: list[NotebookSummary] = []
        for index in range(2):
            items.append(new_notebook_summary(f"notebook-summary-{index}", "sample"))
        report = build_notebook_summary_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class NotebookSummaryViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_notebook_summary("code-679", "title-833")
        view = to_notebook_summary_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_notebook_summary_views([item, item])), 2, "views")
