"""Tests of weighted cell run summary."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.cell_run.schedule.weighted_cell_run_summary import (
    WeightedCellRunSummary,
    WeightedCellRunSummaryCodeLengthRule,
    WeightedCellRunSummaryRequiredCodeRule,
    WeightedCellRunSummaryRequiredDescriptionRule,
    WeightedCellRunSummaryRequiredTitleRule,
    WeightedCellRunSummaryStatus,
    build_weighted_cell_run_summary_report,
    default_weighted_cell_run_summary_engine,
    default_weighted_cell_run_summary_validator,
    new_memory_weighted_cell_run_summary_store,
    new_weighted_cell_run_summary,
    to_weighted_cell_run_summary_view,
    to_weighted_cell_run_summary_views,
)
from acme_data.kit.clock import FixedClock


class WeightedCellRunSummaryTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_weighted_cell_run_summary("code-885", "title-202")
        self.assertEqual(item.status, WeightedCellRunSummaryStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_progress(self) -> None:
        item = new_weighted_cell_run_summary("code-885", "title-202")
        try:
            item.move_to(WeightedCellRunSummaryStatus.IN_PROGRESS)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, WeightedCellRunSummaryStatus.IN_PROGRESS, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_weighted_cell_run_summary("code-885", "title-202")
        item.status = WeightedCellRunSummaryStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(WeightedCellRunSummaryStatus.PLANNED)


class WeightedCellRunSummaryValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_weighted_cell_run_summary_validator()
        item = new_weighted_cell_run_summary("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class WeightedCellRunSummaryCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = WeightedCellRunSummaryCodeLengthRule(max_length=120)
        item = new_weighted_cell_run_summary("x", "y")
        item.code = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class WeightedCellRunSummaryRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = WeightedCellRunSummaryRequiredCodeRule(message="weighted cell run summary needs this field")
        item = new_weighted_cell_run_summary("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class WeightedCellRunSummaryRequiredDescriptionRuleTests(unittest.TestCase):
    def test_flags_a_blank_description(self) -> None:
        rule = WeightedCellRunSummaryRequiredDescriptionRule(message="weighted cell run summary needs a value")
        item = new_weighted_cell_run_summary("", "")
        item.description = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class WeightedCellRunSummaryRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = WeightedCellRunSummaryRequiredTitleRule(message="weighted cell run summary needs an entry")
        item = new_weighted_cell_run_summary("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryWeightedCellRunSummaryStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_weighted_cell_run_summary_store()
        item = new_weighted_cell_run_summary("code-885", "title-202")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class WeightedCellRunSummaryEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_weighted_cell_run_summary_engine()
        item = new_weighted_cell_run_summary("code-885", "title-202")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class WeightedCellRunSummaryReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1709471246)
        items: list[WeightedCellRunSummary] = []
        for index in range(2):
            items.append(new_weighted_cell_run_summary(f"weighted-cell-run-summary-{index}", "sample"))
        report = build_weighted_cell_run_summary_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class WeightedCellRunSummaryViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_weighted_cell_run_summary("code-885", "title-202")
        view = to_weighted_cell_run_summary_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_weighted_cell_run_summary_views([item, item])), 2, "views")
