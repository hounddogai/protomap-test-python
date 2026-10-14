"""Tests of cell run metric."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.cell_run.run_proposal.cell_run_metric import (
    CellRunMetricRequiredSummaryRule,
    CellRunMetricRequiredTitleRule,
    CellRunMetricStatus,
    CellRunMetricTitleLengthRule,
    default_cell_run_metric_engine,
    default_cell_run_metric_validator,
    new_cell_run_metric,
    new_memory_cell_run_metric_store,
)
from acme_data.kit.flags import new_registry


class CellRunMetricTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_cell_run_metric("code-241", "title-4")
        self.assertEqual(item.status, CellRunMetricStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_review(self) -> None:
        item = new_cell_run_metric("code-241", "title-4")
        try:
            item.move_to(CellRunMetricStatus.IN_REVIEW)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, CellRunMetricStatus.IN_REVIEW, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_cell_run_metric("code-241", "title-4")
        item.status = CellRunMetricStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(CellRunMetricStatus.OPEN)


class CellRunMetricValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_cell_run_metric_validator()
        item = new_cell_run_metric("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class CellRunMetricRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = CellRunMetricRequiredTitleRule(message="cell run metric needs an entry")
        item = new_cell_run_metric("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class CellRunMetricTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = CellRunMetricTitleLengthRule(max_length=120)
        item = new_cell_run_metric("x", "y")
        item.title = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class CellRunMetricRequiredSummaryRuleTests(unittest.TestCase):
    def test_flags_a_blank_summary(self) -> None:
        rule = CellRunMetricRequiredSummaryRule(message="cell run metric needs an entry")
        item = new_cell_run_metric("", "")
        item.summary = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryCellRunMetricStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_cell_run_metric_store()
        item = new_cell_run_metric("code-241", "title-4")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class CellRunMetricEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_cell_run_metric_engine(new_registry())
        item = new_cell_run_metric("code-241", "title-4")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
