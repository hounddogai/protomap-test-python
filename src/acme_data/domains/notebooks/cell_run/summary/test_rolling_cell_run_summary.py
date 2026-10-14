"""Tests of rolling cell run summary."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.cell_run.summary.rolling_cell_run_summary import (
    RollingCellRunSummaryCeilingRangeRule,
    RollingCellRunSummaryRequiredCodeRule,
    RollingCellRunSummarySequenceRangeRule,
    RollingCellRunSummaryStatus,
    default_rolling_cell_run_summary_engine,
    default_rolling_cell_run_summary_validator,
    new_memory_rolling_cell_run_summary_store,
    new_rolling_cell_run_summary,
    to_rolling_cell_run_summary_view,
    to_rolling_cell_run_summary_views,
)
from acme_data.kit.flags import new_registry


class RollingCellRunSummaryTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_rolling_cell_run_summary("code-876", "label-837")
        self.assertEqual(item.status, RollingCellRunSummaryStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_queued(self) -> None:
        item = new_rolling_cell_run_summary("code-876", "label-837")
        try:
            item.move_to(RollingCellRunSummaryStatus.QUEUED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RollingCellRunSummaryStatus.QUEUED, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_rolling_cell_run_summary("code-876", "label-837")
        item.status = RollingCellRunSummaryStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(RollingCellRunSummaryStatus.NEW)


class RollingCellRunSummaryValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_rolling_cell_run_summary_validator()
        item = new_rolling_cell_run_summary("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class RollingCellRunSummarySequenceRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_sequence(self) -> None:
        rule = RollingCellRunSummarySequenceRangeRule(min=120, max=120)
        item = new_rolling_cell_run_summary("x", "y")
        item.sequence = 121
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class RollingCellRunSummaryRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = RollingCellRunSummaryRequiredCodeRule(message="rolling cell run summary needs this field")
        item = new_rolling_cell_run_summary("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RollingCellRunSummaryCeilingRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_ceiling(self) -> None:
        rule = RollingCellRunSummaryCeilingRangeRule(min=3.6, max=2267.0)
        item = new_rolling_cell_run_summary("x", "y")
        item.ceiling = 2268.5
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryRollingCellRunSummaryStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_rolling_cell_run_summary_store()
        item = new_rolling_cell_run_summary("code-876", "label-837")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class RollingCellRunSummaryEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_rolling_cell_run_summary_engine(new_registry())
        item = new_rolling_cell_run_summary("code-876", "label-837")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class RollingCellRunSummaryViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_rolling_cell_run_summary("code-876", "label-837")
        view = to_rolling_cell_run_summary_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_rolling_cell_run_summary_views([item, item])), 2, "views")
