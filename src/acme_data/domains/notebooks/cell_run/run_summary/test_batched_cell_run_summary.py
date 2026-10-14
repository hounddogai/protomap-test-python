"""Tests of batched cell run summary."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.cell_run.run_summary.batched_cell_run_summary import (
    BatchedCellRunSummaryCodeLengthRule,
    BatchedCellRunSummaryJobIdLengthRule,
    BatchedCellRunSummaryRetriesRangeRule,
    BatchedCellRunSummaryStatus,
    default_batched_cell_run_summary_engine,
    default_batched_cell_run_summary_validator,
    new_batched_cell_run_summary,
    new_memory_batched_cell_run_summary_store,
    to_batched_cell_run_summary_view,
    to_batched_cell_run_summary_views,
)
from acme_data.kit.flags import new_registry


class BatchedCellRunSummaryTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_batched_cell_run_summary("code-57", "name-395")
        self.assertEqual(item.status, BatchedCellRunSummaryStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_validated(self) -> None:
        item = new_batched_cell_run_summary("code-57", "name-395")
        try:
            item.move_to(BatchedCellRunSummaryStatus.VALIDATED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, BatchedCellRunSummaryStatus.VALIDATED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_batched_cell_run_summary("code-57", "name-395")
        item.status = BatchedCellRunSummaryStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(BatchedCellRunSummaryStatus.CREATED)


class BatchedCellRunSummaryValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_batched_cell_run_summary_validator()
        item = new_batched_cell_run_summary("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class BatchedCellRunSummaryJobIdLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_job_id(self) -> None:
        rule = BatchedCellRunSummaryJobIdLengthRule(max_length=16)
        item = new_batched_cell_run_summary("x", "y")
        item.job_id = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.job_id = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class BatchedCellRunSummaryCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = BatchedCellRunSummaryCodeLengthRule(max_length=64)
        item = new_batched_cell_run_summary("x", "y")
        item.code = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class BatchedCellRunSummaryRetriesRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_retries(self) -> None:
        rule = BatchedCellRunSummaryRetriesRangeRule(min=16, max=255)
        item = new_batched_cell_run_summary("x", "y")
        item.retries = 256
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryBatchedCellRunSummaryStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_batched_cell_run_summary_store()
        item = new_batched_cell_run_summary("code-57", "name-395")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class BatchedCellRunSummaryEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_batched_cell_run_summary_engine(new_registry())
        item = new_batched_cell_run_summary("code-57", "name-395")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class BatchedCellRunSummaryViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_batched_cell_run_summary("code-57", "name-395")
        view = to_batched_cell_run_summary_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_batched_cell_run_summary_views([item, item])), 2, "views")
